#!/usr/bin/env python3
"""Recorded adapter defaults must not pin ClickHouse read caches or scrape intervals."""

import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

CH_ADAPTERS = ("clickhouse",)
FORBIDDEN_CH_SETTINGS = (
    "uncompressed_cache_size",
    "columns_and_secondary_indices_sizes_lazy_calculation",
    "max_server_memory_usage_to_ram_ratio",
)
EAGER_CH_SNIPPETS = (
    "<async_load_databases>false</async_load_databases>",
    "<primary_key_lazy_load>0</primary_key_lazy_load>",
)
PROM_YAMLS = (
    ROOT / "prometheus" / "config" / "prometheus.yml",
    ROOT / "thanos" / "config" / "prometheus.yml",
)


class ReadFairnessDefaultsTests(unittest.TestCase):
    def test_clickhouse_templates_omit_read_tuning(self):
        for adapter in CH_ADAPTERS:
            for name in ("config.xml", "users.xml"):
                text = (ROOT / adapter / "config" / name).read_text()
                for setting in FORBIDDEN_CH_SETTINGS:
                    self.assertNotIn(
                        setting,
                        text,
                        f"{adapter}/config/{name} still sets {setting}",
                    )

    def test_clickhouse_templates_eager_load_metadata(self):
        for adapter in CH_ADAPTERS:
            text = (ROOT / adapter / "config" / "config.xml").read_text()
            for snippet in EAGER_CH_SNIPPETS:
                self.assertIn(snippet, text, adapter)

    def test_clickhouse_scripts_omit_low_ram_cache_rewrite(self):
        for adapter in CH_ADAPTERS:
            text = (ROOT / adapter / "benchmark.sh").read_text()
            self.assertNotIn("uncompressed_cache_size", text, adapter)
            self.assertNotIn("max_server_memory_usage_to_ram_ratio", text, adapter)
            self.assertNotIn("25165824", text, adapter)

    def test_clickhouse_users_keep_recent_samples_flag(self):
        for adapter in CH_ADAPTERS:
            text = (ROOT / adapter / "config" / "users.xml").read_text()
            self.assertIn("time_series_prefer_recent_samples_table", text, adapter)

    def test_clickhouse_users_raise_parts_to_throw_insert(self):
        for adapter in CH_ADAPTERS:
            text = (ROOT / adapter / "config" / "users.xml").read_text()
            self.assertIn(
                "<parts_to_throw_insert>10000</parts_to_throw_insert>",
                text,
                adapter,
            )

    def test_clickhouse_generated_config_omits_read_tuning(self):
        for adapter in CH_ADAPTERS:
            template = ROOT / adapter / "config" / "config.xml"
            with tempfile.TemporaryDirectory() as work:
                generated = pathlib.Path(work) / "config.xml"
                rendered = subprocess.run(
                    [
                        "sed",
                        "-e",
                        f"s|@@DATA_DIR@@|{work}|g",
                        "-e",
                        "s|@@HTTP_PORT@@|18123|g",
                        "-e",
                        "s|@@TCP_PORT@@|19000|g",
                    ],
                    input=template.read_text(),
                    check=True,
                    text=True,
                    capture_output=True,
                )
                generated.write_text(rendered.stdout)
                text = generated.read_text()
                self.assertIn("<path>", text)
                for setting in FORBIDDEN_CH_SETTINGS:
                    self.assertNotIn(setting, text, adapter)
                for snippet in EAGER_CH_SNIPPETS:
                    self.assertIn(snippet, text, adapter)

    def test_mimir_disables_index_header_lazy_loading(self):
        text = (ROOT / "mimir" / "config" / "mimir.yaml").read_text()
        self.assertRegex(
            text,
            r"index_header:\n\s+lazy_loading_enabled:\s+false",
        )

    def test_prometheus_yamls_omit_scrape_intervals(self):
        key = re.compile(r"^\s*(scrape_interval|evaluation_interval)\s*:", re.M)
        for path in PROM_YAMLS:
            text = path.read_text()
            self.assertIsNone(key.search(text), path)


if __name__ == "__main__":
    unittest.main()
