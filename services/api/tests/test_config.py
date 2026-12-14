import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import Settings


class ConfigTests(unittest.TestCase):
    def test_ark_example_uses_runtime_defaults(self):
        root = Path(__file__).resolve().parents[3]
        sample = dict(
            line.split("=", 1)
            for line in (root / ".env.example").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        )
        with patch.dict(os.environ, {}, clear=True):
            defaults = Settings.from_env(root)
        expected = {
            "ARK_AGENT_BASE_URL": defaults.agent_base_url,
            "ARK_AGENT_MODEL": defaults.agent_model,
            "ARK_IMAGE_BASE_URL": defaults.image_base_url,
            "ARK_IMAGE_MODEL": defaults.image_model,
        }
        self.assertEqual(expected, {name: sample.get(name) for name in expected})
