import json
from dataclasses import replace
from threading import Lock
from uuid import uuid4

from .database import DESIGNKIT_SESSION_ID
from .media import MediaValidationError
from .providers.designkit import DesignKitError, UNSUCCESSFUL_BATCH_STATUSES
from .repositories import utc_now


class DesignKitSuites:
    def __init__(self, repository, media_store, provider):
        self.database = repository.database
        self.repository = repository
        self.media = media_store
        self.provider = provider
        self._locks = tuple(Lock() for _ in range(32))

    def recover(self):
        with self.database.connect() as connection:
            connection.execute(
                """UPDATE designkit_suites SET status = 'UNKNOWN', updated_at = ?,
                   error = '上次提交结果待确认，请先到美图生成记录核对。'
                   WHERE status = 'SUBMITTING'""",
                (utc_now(),),
            )

    def create(self, request_id, options, file):
        with self._locks[hash(request_id) % len(self._locks)]:
            now = utc_now()
            with self.database.connect() as connection:
                existing = connection.execute("SELECT id FROM designkit_suites WHERE request_id = ?", (request_id,)).fetchone()
                if existing:
                    return self.get(existing["id"]), False
                connection.execute(
                    "INSERT OR IGNORE INTO agent_sessions(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (DESIGNKIT_SESSION_ID, "美图套图", now, now),
                )
            asset = self.media.save_upload(
                DESIGNKIT_SESSION_ID, file.filename or "商品图", file.content_type or "", file.file,
            )
            job_id = str(uuid4())
            with self.database.connect() as connection:
                connection.execute(
                    """INSERT INTO designkit_suites
                       (id, request_id, source_asset_id, options_json, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 'SUBMITTING', ?, ?)""",
                    (job_id, request_id, asset.id, json.dumps(options, ensure_ascii=False), now, now),
                )
            return self.get(job_id), True

    def submit(self, job_id):
        job = self._row(job_id)
        if job["status"] != "SUBMITTING":
            return
        try:
            asset = self.repository.get_asset(job["source_asset_id"])
            data = self.media.resolve_registered(asset.opaque_name).read_bytes()
            image_url = self.provider.upload(data, asset.media_type)
            batch_id = self.provider.submit(image_url, json.loads(job["options_json"]), job_id.upper())
        except DesignKitError as error:
            self._update(job_id, status="UNKNOWN" if error.ambiguous else "FAILED", error=str(error))
            return
        except (OSError, KeyError, MediaValidationError):
            self._update(job_id, status="FAILED", error="无法读取本机商品图，请检查它是否仍在素材目录。")
            return
        self._update(job_id, status="PROCESSING", batch_id=batch_id, error=None)

    def refresh(self, job_id):
        lock = self._locks[hash(job_id) % len(self._locks)]
        if not lock.acquire(blocking=False):
            return self.get(job_id)
        try:
            job = self._row(job_id)
            if job["status"] != "PROCESSING" or not job["batch_id"]:
                return self.get(job_id)
            try:
                result = self.provider.poll(job["batch_id"])
            except DesignKitError as error:
                self._update(job_id, error=str(error))
                return self.get(job_id)
            result, aliases, pending_aliases, prefetched, download_error = self._reconcile_legacy_slots(job, result)
            existing, progress, total = self._record_poll(job_id, result, aliases, pending_aliases)
            slots = progress["slots"]
            positions = {slot: position for position, slot in enumerate(slots)}
            for image in result.images:
                if not image.url or image.slot in existing:
                    continue
                try:
                    data = prefetched.get(image.slot) or self.provider.download(image.url)
                    asset = self.media.save_generated(DESIGNKIT_SESSION_ID, data.data, data.media_type)
                except (DesignKitError, MediaValidationError, OSError) as error:
                    download_error = str(error) if isinstance(error, DesignKitError) else "暂时无法保存成图，请继续查询原任务。"
                    continue
                with self.database.connect() as connection:
                    connection.execute(
                        """INSERT INTO designkit_items(id, suite_id, slot, position, label, asset_id)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (str(uuid4()), job_id, image.slot, positions[image.slot], image.label, asset.id),
                    )
                existing.add(image.slot)
            status = "PROCESSING"
            failed = {slot for slot, state in slots.items() if state == "FAILED"}
            has_finish_evidence = progress["expected_total"] or progress["terminal_status"] or progress["announced_roster"]
            pending_downloads = any(state == "AVAILABLE" and slot not in existing for slot, state in slots.items())
            explicit_failure = progress["terminal_status"] in UNSUCCESSFUL_BATCH_STATUSES
            if explicit_failure and not pending_downloads and not any(pending_aliases.values()):
                status = "PARTIAL" if existing else "FAILED"
            elif not explicit_failure and has_finish_evidence and total and not pending_aliases and len(existing | failed) >= total:
                status = "COMPLETED" if len(existing) >= total else "PARTIAL" if existing else "FAILED"
            if status == "PARTIAL":
                download_error = "美图有图片未生成，已保存返回的图片。"
            elif status == "FAILED":
                download_error = "美图未返回成图，请到美图生成记录核对。"
            self._update(job_id, status=status, error=download_error)
            return self.get(job_id)
        finally:
            lock.release()

    def _reconcile_legacy_slots(self, job, result):
        progress = json.loads(job["poll_state_json"])
        aliases = progress.get("aliases", {})
        pending = progress.get("pending_aliases", {})
        prefetched = {}
        error = None
        if not any(image.legacy_slot for image in result.images):
            return result, aliases, pending, prefetched, error

        with self.database.connect() as connection:
            saved = {item["slot"]: item for item in connection.execute(
                """SELECT item.slot, item.label, asset.opaque_name, asset.size_bytes
                   FROM designkit_items item JOIN assets asset ON asset.id = item.asset_id
                   WHERE item.suite_id = ?""", (job["id"],),
            )}
        claimed = set(aliases.values())
        images = []
        for image in result.images:
            if image.slot in aliases:
                pending.pop(image.slot, None)
                images.append(replace(image, slot=aliases[image.slot]))
                continue
            prior = saved.get(image.legacy_slot)
            if (image.slot in saved or prior is None
                    or prior["label"] != image.label or image.legacy_slot in claimed):
                pending.pop(image.slot, None)
                images.append(image)
                continue
            if not image.url:
                if image.failed:
                    pending.pop(image.slot, None)
                    images.append(image)
                else:
                    pending.setdefault(image.slot, False)
                continue
            # A positional key and label may be shared by different images in disjoint results.
            # Only identical media can establish that the historical item and its adoption should be reused.
            try:
                data = self.provider.download(image.url)
            except DesignKitError as problem:
                pending[image.slot] = True
                error = str(problem)
                continue
            pending.pop(image.slot, None)
            try:
                same_media = prior["size_bytes"] == len(data.data) and (
                    self.media.resolve_registered(prior["opaque_name"]).read_bytes() == data.data
                )
            except (KeyError, MediaValidationError, OSError):
                same_media = False
            if same_media:
                aliases[image.slot] = image.legacy_slot
                claimed.add(image.legacy_slot)
                images.append(replace(image, slot=image.legacy_slot))
            else:
                prefetched[image.slot] = data
                images.append(image)
        return replace(result, images=tuple(images)), aliases, pending, prefetched, error

    def _record_poll(self, job_id, result, aliases, pending_aliases):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            job = connection.execute(
                "SELECT total, poll_state_json FROM designkit_suites WHERE id = ?", (job_id,),
            ).fetchone()
            existing = [row["slot"] for row in connection.execute(
                "SELECT slot FROM designkit_items WHERE suite_id = ? ORDER BY position, id", (job_id,),
            )]
            progress = json.loads(job["poll_state_json"])
            slots = progress.setdefault("slots", {})
            merged_aliases = {slot for slot in aliases if slot in slots}
            for slot in merged_aliases:
                slots.pop(slot)
            for slot in existing:
                slots[slot] = "AVAILABLE"
            for image in result.images:
                if image.url:
                    slots[image.slot] = "AVAILABLE"
                elif image.failed:
                    slots[image.slot] = "FAILED"
                else:
                    slots.setdefault(image.slot, "PENDING")
            # Older provider responses announce expected slots as rows without an image URL.
            # Ready files alone do not establish that the provider has returned the full suite.
            progress["announced_roster"] = progress.get("announced_roster", False) or any(
                state == "PENDING" for state in slots.values()
            )
            progress["expected_total"] = max(progress.get("expected_total", 0), result.expected_total or 0)
            progress["terminal_status"] = result.terminal_status or progress.get("terminal_status")
            progress["aliases"] = aliases
            progress["pending_aliases"] = pending_aliases
            total = max(job["total"] - len(merged_aliases), len(slots), progress["expected_total"])
            connection.execute(
                "UPDATE designkit_suites SET total = ?, poll_state_json = ? WHERE id = ?",
                (total, json.dumps(progress, ensure_ascii=False), job_id),
            )
        return set(existing), progress, total

    def _row(self, job_id):
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM designkit_suites WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return row

    def _update(self, job_id, *, error, status=None, batch_id=None):
        with self.database.connect() as connection:
            connection.execute(
                """UPDATE designkit_suites SET status = COALESCE(?, status), batch_id = COALESCE(?, batch_id),
                   error = ?, updated_at = ? WHERE id = ?""",
                (status, batch_id, error, utc_now(), job_id),
            )

    def list(self):
        with self.database.connect() as connection:
            rows = connection.execute("SELECT * FROM designkit_suites ORDER BY created_at DESC LIMIT 30").fetchall()
        return [self._payload(row) for row in rows]

    def get(self, job_id):
        return self._payload(self._row(job_id))

    def _payload(self, row):
        with self.database.connect() as connection:
            items = connection.execute(
                """SELECT item.id, item.label, item.adopted_at, asset.opaque_name
                   FROM designkit_items item JOIN assets asset ON asset.id = item.asset_id
                   WHERE item.suite_id = ? ORDER BY item.position, item.id""", (row["id"],),
            ).fetchall()
        return {
            "id": row["id"], "batchId": row["batch_id"], "status": row["status"], "total": row["total"],
            "options": json.loads(row["options_json"]), "message": row["error"], "createdAt": row["created_at"],
            "items": [{"id": item["id"], "label": item["label"], "opaqueName": item["opaque_name"],
                       "adopted": item["adopted_at"] is not None} for item in items],
        }

    def set_adopted(self, job_id, item_id, adopted):
        with self.database.connect() as connection:
            changed = connection.execute(
                "UPDATE designkit_items SET adopted_at = ? WHERE id = ? AND suite_id = ?",
                (utc_now() if adopted else None, item_id, job_id),
            ).rowcount
        if not changed:
            raise KeyError(item_id)
        return self.get(job_id)
