"use client";

import { STATUS_LABELS, type DesignKitCapability } from "@creation-engine/contracts";
import { ArrowLeft, ArrowUpRight, Download, Images, ImageUp, RefreshCw } from "lucide-react";
import Link from "next/link";
import { FormEvent, useEffect, useRef, useState } from "react";

import { agentMediaUrl } from "@/lib/agent-api";
import { POLLING_WINDOW_MS, usePolling } from "@/lib/usePolling";
import {
  type DesignKitOptions, type DesignKitSuite, designKitApi, designKitLanguages,
  designKitMarkets, designKitPlatforms, designKitRatios,
} from "@/lib/designkit-api";

const defaults: DesignKitOptions = { description: "", platform: "taobao", market: "CN", language: "Chinese", aspectRatio: "1:1" };
const active = (job: DesignKitSuite) => job.status === "SUBMITTING" || job.status === "PROCESSING";

function report(error: unknown) {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

export function DesignKitWorkspace({ api = designKitApi }: { api?: typeof designKitApi }) {
  const [capability, setCapability] = useState<DesignKitCapability | null>(null);
  const configured = capability?.configured;
  const [token, setToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [options, setOptions] = useState(defaults);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<{ file: File; url: string } | null>(null);
  const [jobs, setJobs] = useState<DesignKitSuite[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const requestId = useRef<string | null>(null);
  const submitting = useRef(false);
  const upload = useRef<HTMLInputElement | null>(null);
  const current = jobs.find((job) => job.id === selected) ?? jobs[0];

  useEffect(() => {
    let disposed = false;
    Promise.all([api.capability(), api.list()]).then(([capability, suites]) => {
      if (disposed) return;
      setCapability(capability);
      setJobs(suites);
    }).catch((reason) => { if (!disposed) setError(report(reason)); });
    return () => { disposed = true; };
  }, [api]);

  useEffect(() => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    let disposed = false;
    queueMicrotask(() => { if (!disposed) setPreview({ file, url }); });
    return () => { disposed = true; URL.revokeObjectURL(url); };
  }, [file]);

  function putJob(job: DesignKitSuite) {
    setJobs((items) => items.some((item) => item.id === job.id)
      ? items.map((item) => item.id === job.id ? job : item) : [job, ...items]);
  }

  const pending = current && active(current) ? current : null;
  const createdAt = Date.parse(pending?.createdAt ?? "");
  const polling = usePolling({
    scope: pending?.id ?? null,
    enabled: Boolean(configured && !busy && !pending?.message),
    initialDelayMs: 3000,
    intervalMs: 4000,
    deadlineAt: Number.isFinite(createdAt) ? createdAt + POLLING_WINDOW_MS : undefined,
    async poll(isCurrent) {
      if (!pending || busy) return;
      const { id, status } = pending;
      const next = await (status === "SUBMITTING" ? api.load(id) : api.refresh(id));
      if (isCurrent()) putJob(next);
    },
  });

  async function act(action: () => Promise<void>) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(report(reason));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !configured || !options.description.trim()) return;
    void act(async () => {
      requestId.current ??= crypto.randomUUID();
      const suite = await api.submit({ ...options, description: options.description.trim() }, file, requestId.current);
      putJob(suite);
      setSelected(suite.id);
      requestId.current = null;
      setFile(null);
      if (upload.current) upload.current.value = "";
    });
  }

  function selectOption<K extends keyof DesignKitOptions>(key: K, value: DesignKitOptions[K]) {
    requestId.current = null;
    setOptions((prior) => ({ ...prior, [key]: value }));
  }

  return <main className="designkit-workspace">
    <header className="designkit-header">
      <Link href="/"><ArrowLeft size={17} />造物引擎</Link>
      <div><h1>美图商品套图</h1><p>上传商品原图，按平台、画幅和卖点生成一套商品素材。</p>
        {capability?.tokenSource === "runtime" && !showToken ? <p>正在使用本次运行的 Token，重启后需重新填写。</p> : null}
      </div>
      <button type="button" onClick={() => setShowToken((open) => !open)} aria-expanded={showToken}>
        {configured ? "已设置 Token" : "设置美图 Token"}
      </button>
    </header>
    {showToken || configured === false ? <form className="designkit-token" onSubmit={(event) => {
      event.preventDefault();
      void act(async () => {
        const reply = await api.setToken(token.trim());
        setCapability(reply);
        setToken("");
        setShowToken(false);
      });
    }}>
      <label htmlFor="designkit-token">美图 API Token</label>
      <input id="designkit-token" type="password" minLength={8} maxLength={512} value={token}
        autoComplete="off" placeholder="粘贴美图开发者页面的 Token" disabled={busy}
        onChange={(event) => setToken(event.target.value)} />
      <button className="designkit-primary" disabled={busy || token.trim().length < 8}>保存</button>
      <a href="https://www.designkit.cn/openclaw" target="_blank" rel="noreferrer">获取 Token <ArrowUpRight size={14} /></a>
      <small>服务重启后需要重新填写页面保存的 Token。每次启动也会读取环境变量 DESIGNKIT_OPENCLAW_AK。</small>
    </form> : null}
    {error ? <p className="designkit-alert" role="alert">{error}</p> : null}
    {notice ? <p className="designkit-notice" role="status">{notice}</p> : null}
    <div className="designkit-columns">
      <form className="designkit-panel designkit-form" id="designkit-form" onSubmit={submit}>
        <h2>生成套图</h2>
        <label className="designkit-upload">
          {preview && preview.file === file ? <img src={preview.url} alt="商品原图预览" /> : <ImageUp size={24} />}
          <span>{file ? file.name : "上传商品原图"}</span>
          <small>PNG、JPEG 或 WebP，最大 30MB</small>
          <input type="file" ref={upload} aria-label="上传商品原图" accept="image/png,image/jpeg,image/webp"
            disabled={busy} onChange={(event) => {
              requestId.current = null;
              const next = event.target.files?.[0] ?? null;
              if (next && next.size > 30 * 1024 * 1024) {
                setError("商品原图不能超过 30MB。");
                event.target.value = "";
                setFile(null);
                return;
              }
              setFile(next);
              setError("");
            }} />
        </label>
        <label>商品信息和出图要求
          <textarea rows={5} maxLength={2000} value={options.description} disabled={busy}
            onChange={(event) => selectOption("description", event.target.value)}
            placeholder="例如：浅色泵瓶与包装盒居中，红金促销风格。标题只写「好物精选」，价格留白。" />
        </label>
        <div className="designkit-options">
          <label>平台<select value={options.platform} disabled={busy}
            onChange={(event) => selectOption("platform", event.target.value as DesignKitOptions["platform"])}>
            {Object.entries(designKitPlatforms).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>市场<select value={options.market} disabled={busy}
            onChange={(event) => selectOption("market", event.target.value as DesignKitOptions["market"])}>
            {Object.entries(designKitMarkets).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>语言<select value={options.language} disabled={busy}
            onChange={(event) => selectOption("language", event.target.value as DesignKitOptions["language"])}>
            {Object.entries(designKitLanguages).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>画幅<select value={options.aspectRatio} disabled={busy}
            onChange={(event) => selectOption("aspectRatio", event.target.value as DesignKitOptions["aspectRatio"])}>
            {designKitRatios.map((ratio) => <option key={ratio}>{ratio}</option>)}
          </select></label>
        </div>
        <p className="designkit-hint">此入口通过文字指定风格。需要上传单独的风格参考图时，可用
          <a href="https://www.designkit.cn/product-kit/clone" target="_blank" rel="noreferrer">美图爆款图复刻 <ArrowUpRight size={13} /></a>。
        </p>
        <p className="designkit-hint" id="designkit-fee">生成费用由美图账户承担。</p>
        <button className="designkit-primary designkit-submit" type="submit" aria-describedby="designkit-fee"
          disabled={busy || !configured || !file || !options.description.trim()}><Images size={18} />确认生成</button>
      </form>
      <section className="designkit-panel designkit-results">
        <div className="designkit-panel-heading"><h2>生成记录</h2>
          {pending ? <button type="button" disabled={busy} onClick={polling.refresh}><RefreshCw size={15} />查询原任务</button> : null}
        </div>
        {polling.issue ? <p className="designkit-alert" role="alert">
          {polling.issue.kind === "timeout" ? "自动查询已达到 10 分钟上限，可以手动查询原任务。" : report(polling.issue.reason)}
        </p> : null}
        {jobs.length > 1 ? <label className="designkit-history">选择任务
          <select value={current?.id} onChange={(event) => setSelected(event.target.value)}>
            {jobs.map((job) => <option key={job.id} value={job.id}>{job.options.description.slice(0, 26)} · {STATUS_LABELS.designKit[job.status]}</option>)}
          </select></label> : null}
        {!current ? <div className="designkit-empty"><Images size={30} /><p>生成后可在这里预览、选图和下载。</p></div> : <>
          <div className="designkit-job">
            <strong>{STATUS_LABELS.designKit[current.status]}</strong>
            <span>{current.items.length}{current.total && (!active(current) || current.total > current.items.length)
              ? ` / ${current.total}` : ""} 张已保存</span>
            {current.batchId ? <small>美图任务编号 {current.batchId}</small> : null}
          </div>
          {current.message ? <p className="designkit-alert" role="status">{current.message}</p> : null}
          {current.status === "UNKNOWN" ? <p className="designkit-hint">
            请先在 <a href="https://www.designkit.cn/product-kit" target="_blank" rel="noreferrer">美图生成记录</a> 核对这次提交。
          </p> : null}
          {!current.items.length && active(current) ? <p className="designkit-hint">美图返回第一张图后即可预览，也可以稍后回来查询。</p> : null}
          {current.items.length ? <ul className="designkit-image-grid">{current.items.map((item) => <li key={item.id}>
            <img src={agentMediaUrl(item.opaqueName)} alt={item.label} loading="lazy" />
            <div className="designkit-image-title"><strong>{item.label}</strong><small>{item.adopted ? "已确认采用" : "待人工确认"}</small></div>
            <div className="designkit-image-actions">
              <a download href={`${agentMediaUrl(item.opaqueName)}?download=1${item.adopted ? "" : "&draft=1"}`}>
                <Download size={14} />{item.adopted ? "下载" : "下载草稿"}
              </a>
              <Link href={`/designkit/${current.id}/${item.id}`}>编辑</Link>
              <button type="button" disabled={busy} onClick={() => void act(async () => {
                putJob(await api.adopt(current.id, item.id, !item.adopted));
              })}>{item.adopted ? "撤销采用" : "确认采用"}</button>
            </div>
          </li>)}</ul> : null}
          {current.items.some((item) => item.adopted) ? <button type="button" disabled={busy} onClick={() => {
            requestId.current = null;
            setOptions(current.options);
            setNotice("已沿用这组要求，可修改后重新提交。");
            document.getElementById("designkit-form")?.scrollIntoView({ behavior: "smooth", block: "start" });
          }}>下次沿用这组要求</button> : null}
        </>}
      </section>
    </div>
  </main>;
}
