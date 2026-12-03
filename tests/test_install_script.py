"""Tests for the Aurora widget installer, launcher and user documentation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import wave

ROOT = Path(__file__).resolve().parent.parent
INSTALLER = ROOT / "Install-Widget.ps1"
START_BAT = ROOT / "start_widget.bat"
README = ROOT / "README.md"
REQUIREMENTS = ROOT / "requirements.txt"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def normalized_path(value: str) -> str:
    if value.lower().startswith("file:///"):
        value = value[8:]
    return os.path.normcase(os.path.normpath(value.replace("/", "\\")))


def plugin_entry_matches(entry: object, plugin_dir: Path) -> bool:
    value = entry.get("package") if isinstance(entry, dict) else entry
    return isinstance(value, str) and normalized_path(value) == normalized_path(
        str(plugin_dir)
    )


class InstallerSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = read(INSTALLER)

    def test_copies_runtime_assets_and_plugin_to_widget_directory(self) -> None:
        self.assertIn("Copy-Item", self.source)
        for name in ("widget.py", "start_widget.bat", "requirements.txt", "assets", "plugin"):
            with self.subTest(name=name):
                self.assertIn(name, self.source)
        self.assertIn(".config", self.source)
        self.assertIn("opencode", self.source)
        self.assertIn("widget", self.source)

    def test_bundles_sounds_and_copies_assets_recursively(self) -> None:
        sounds = ROOT / "assets" / "sounds"
        for name in ("question.wav", "completed.wav"):
            path = sounds / name
            with self.subTest(name=name):
                self.assertTrue(path.is_file(), f"missing sound asset: {path}")
                self.assertLess(path.stat().st_size, 10 * 1024)
                with wave.open(str(path), "rb") as audio:
                    self.assertEqual(audio.getnchannels(), 1)
                    self.assertEqual(audio.getsampwidth(), 2)
                    self.assertEqual(audio.getframerate(), 22050)

        match = re.search(r"(?ms)^function Copy-Runtime \{.*?^\}", self.source)
        self.assertIsNotNone(match, "Copy-Runtime function missing")
        copy_runtime = match.group(0)
        self.assertIn('"assets"', copy_runtime)
        self.assertIn("Copy-Item", copy_runtime)
        self.assertIn("-Recurse", copy_runtime)

    def test_creates_private_venv_and_installs_requirements(self) -> None:
        for fragment in (".venv", "Scripts", "pythonw.exe", "-m venv", "-m pip install", "requirements.txt"):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.source)

    def test_plugin_idempotency_handles_object_form_entries(self) -> None:
        self.assertIn('"package"', self.source)
        target = Path("C:/tmp/widget/plugin")
        self.assertTrue(plugin_entry_matches({"package": str(target)}, target))

    def test_copy_and_venv_steps_are_idempotent(self) -> None:
        self.assertIn("-Force", self.source)
        self.assertIn("Test-Path", self.source)
        self.assertRegex(self.source, r"(?is)Test-Path\s+\$Venv")

    def test_copy_runtime_replaces_directories_without_nesting_or_stale_files(self) -> None:
        match = re.search(
            r"(?ms)^function Copy-Runtime \{.*?^\}",
            self.source,
        )
        self.assertIsNotNone(match, "Copy-Runtime function missing")
        copy_runtime = match.group(0)

        with tempfile.TemporaryDirectory() as temp_name:
            root = Path(temp_name)
            source = root / "src"
            install = root / "install"
            (source / "assets" / "sounds").mkdir(parents=True)
            (source / "plugin" / "src").mkdir(parents=True)
            for name in ("widget.py", "start_widget.bat", "requirements.txt"):
                (source / name).write_text(f"new-{name}", encoding="utf-8")
            (source / "assets" / "icon.txt").write_text("new-icon", encoding="utf-8")
            expected_sounds = {
                "question.wav": b"RIFF-question-bytes",
                "completed.wav": b"RIFF-completed-bytes",
            }
            for name, payload in expected_sounds.items():
                (source / "assets" / "sounds" / name).write_bytes(payload)
            (source / "plugin" / "src" / "rpc.ts").write_text("new-rpc", encoding="utf-8")
            (source / "plugin" / "package.json").write_text('{"name":"new"}', encoding="utf-8")

            stale_plugin = install / "plugin"
            (stale_plugin / "src").mkdir(parents=True)
            (stale_plugin / "plugin" / "src").mkdir(parents=True)
            (install / "assets").mkdir(parents=True)
            (install / "widget.py").write_text("old-widget", encoding="utf-8")
            (install / "start_widget.bat").write_text("old-bat", encoding="utf-8")
            (install / "requirements.txt").write_text("old-req", encoding="utf-8")
            (install / "assets" / "icon.txt").write_text("old-icon", encoding="utf-8")
            (install / "assets" / "stale.txt").write_text("stale", encoding="utf-8")
            (stale_plugin / "src" / "rpc.ts").write_text("old-rpc", encoding="utf-8")
            (stale_plugin / "stale.txt").write_text("stale", encoding="utf-8")
            (stale_plugin / "plugin" / "src" / "rpc.ts").write_text("nested-old", encoding="utf-8")

            source_literal = str(source).replace("'", "''")
            install_literal = str(install).replace("'", "''")
            script = "\n".join(
                [
                    "$ErrorActionPreference = 'Stop'",
                    "Set-StrictMode -Version Latest",
                    f"$Source = '{source_literal}'",
                    f"$InstallDir = '{install_literal}'",
                    copy_runtime,
                    "Copy-Runtime",
                ]
            )
            command = [
                shutil.which("pwsh") or shutil.which("powershell") or "pwsh",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ]
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, 0, "Copy-Runtime failed")

            self.assertEqual((install / "widget.py").read_text(encoding="utf-8"), "new-widget.py")
            self.assertEqual(
                (install / "plugin" / "src" / "rpc.ts").read_text(encoding="utf-8"),
                "new-rpc",
            )
            self.assertFalse((install / "plugin" / "plugin").exists())
            self.assertFalse((install / "plugin" / "stale.txt").exists())
            self.assertFalse((install / "assets" / "stale.txt").exists())
            self.assertEqual(
                (install / "assets" / "icon.txt").read_text(encoding="utf-8"),
                "new-icon",
            )
            for name, payload in expected_sounds.items():
                copied_sound = install / "assets" / "sounds" / name
                with self.subTest(sound=name):
                    self.assertTrue(copied_sound.is_file())
                    self.assertEqual(copied_sound.read_bytes(), payload)

    def test_restarts_service_and_announces_one_time_tui_restart(self) -> None:
        self.assertIn("opencode service restart", self.source)
        combined = " ".join(self.source.split()).lower()
        self.assertIn("existing", combined)
        self.assertIn("tui", combined)
        self.assertIn("restart", combined)
        self.assertIn("once", combined)

    def test_does_not_read_or_print_opencode_service_credentials(self) -> None:
        lowered = self.source.lower()
        self.assertNotIn("service.json", lowered)
        self.assertNotIn("authorization", lowered)
        self.assertNotIn("password", lowered)


class PluginConfigMergeTests(unittest.TestCase):
    """Exercise the real config-merge path with a disposable OpenCode config."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if cls.pwsh is None:
            raise AssertionError("pwsh is required to inspect the installer behaviour")
        if not INSTALLER.exists():
            raise AssertionError(f"missing installer: {INSTALLER}")

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plugin_dir = self.root / "plugin"
        self.plugin_dir.mkdir()
        self.config_path = self.root / "opencode.json"

    def write_config(self, payload: dict) -> None:
        self.config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def run_installer(self, *extra: str) -> subprocess.CompletedProcess[str]:
        return self.run_config_installer(self.config_path, *extra)

    def run_config_installer(self, config: Path, *extra: str) -> subprocess.CompletedProcess[str]:
        command = [
            self.pwsh,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(INSTALLER),
            "-ConfigPath",
            str(config),
            "-PluginPath",
            str(self.plugin_dir),
            "-ConfigOnly",
            *extra,
        ]
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )

    def backups(self) -> list[Path]:
        return self.backups_for(self.config_path)

    def backups_for(self, config: Path) -> list[Path]:
        return sorted(self.root.glob(config.name + ".bak.*"))

    def test_merge_preserves_existing_plugins_and_other_settings(self) -> None:
        secret_marker = "__TEST_SECRET_DO_NOT_ECHO__"
        existing = {"package": "other-plugin", "options": {"enabled": True}}
        self.write_config(
            {
                "plugins": ["existing-plugin", existing],
                "theme": "aurora",
                "secret_marker": secret_marker,
            }
        )

        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(secret_marker, result.stdout + result.stderr)

        merged = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "aurora")
        self.assertEqual(merged["secret_marker"], secret_marker)
        self.assertIn("existing-plugin", merged["plugins"])
        self.assertIn(existing, merged["plugins"])
        self.assertEqual(
            sum(plugin_entry_matches(entry, self.plugin_dir) for entry in merged["plugins"]),
            1,
        )

    def test_second_run_is_idempotent_and_keeps_one_timestamped_backup(self) -> None:
        original = '{\n  "plugins": ["existing-plugin"],\n  "theme": "aurora"\n}'
        self.config_path.write_text(original, encoding="utf-8")

        first = self.run_installer()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), original)

        second = self.run_installer()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(len(self.backups()), 1)

        merged = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(merged["plugins"].count("existing-plugin"), 1)
        self.assertEqual(
            sum(plugin_entry_matches(entry, self.plugin_dir) for entry in merged["plugins"]),
            1,
        )

    def test_missing_config_is_created_with_the_local_plugin(self) -> None:
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.config_path.exists())

        created = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(len(created["plugins"]), 1)
        self.assertTrue(plugin_entry_matches(created["plugins"][0], self.plugin_dir))
        self.assertEqual(self.backups(), [])

    def test_jsonc_config_is_not_rewritten_or_backed_up(self) -> None:
        config = self.root / "opencode.jsonc"
        original = (
            b'{\n  // keep this comment\n  "plugins": ["existing-plugin"],\n  "theme": "aurora"\n}'
        )
        config.write_bytes(original)

        result = self.run_config_installer(config)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(self.backups_for(config), [])

    def test_jsonc_config_warns_to_add_local_plugin_manually(self) -> None:
        config = self.root / "opencode.jsonc"
        config.write_text(
            '{\n  // keep this comment\n  "plugins": ["existing-plugin"],\n  "theme": "aurora"\n}',
            encoding="utf-8",
        )

        result = self.run_config_installer(config)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertRegex(output, r"(?i)automatic plugin registration.*skipped")
        self.assertRegex(output, r"(?i)add the local plugin path manually")
        self.assertIn(str(self.plugin_dir).replace("\\", "/"), output.replace("\\", "/"))
        self.assertNotIn(str(config).replace("\\", "/"), output.replace("\\", "/"))
        self.assertNotIn("already configured", output.lower())


class LauncherTests(unittest.TestCase):
    def test_private_venv_pythonw_is_the_primary_launcher(self) -> None:
        source = read(START_BAT)
        self.assertIn(
            r"%USERPROFILE%\.config\opencode\widget\.venv\Scripts\pythonw.exe",
            source,
        )
        self.assertRegex(source, r"(?i)if\s+exist")
        self.assertIn("start \"\"", source)

    def test_falls_back_to_system_gui_launchers_without_a_console(self) -> None:
        source = read(START_BAT).lower()
        self.assertIn("pyw.exe", source)
        self.assertIn("pythonw.exe", source)
        self.assertNotRegex(source, r"(?<!w)python\.exe")
        self.assertGreaterEqual(source.count("start \"\""), 2)


class DocumentationTests(unittest.TestCase):
    def test_readme_documents_the_complete_pin_contract(self) -> None:
        text = " ".join(read(README).lower().split())
        requirements = {
            "nearest of eight anchors": (
                r"(?:ближайш|nearest)[^.]{0,100}"
                r"(?:8|восьм)[^.]{0,100}(?:anchor|опорн)"
            ),
            "four corners and four sides": (
                r"(?:4|четыр)[^.]{0,80}(?:угл|corner)[^.]{0,100}"
                r"(?:4|четыр)[^.]{0,80}(?:сторон|side)"
            ),
            "screen containing window center": (
                r"(?:монитор|экран)[^.]{0,100}(?:центр|center)[^.]{0,80}"
                r"(?:окн|window)"
            ),
            "available work area and taskbar": (
                r"(?:рабоч[^.]{0,20}област|available work area)[^.]{0,140}"
                r"(?:панел[^.]{0,20}задач|taskbar)"
            ),
            "negative secondary-monitor coordinates": (
                r"(?:отрицательн|negative)[^.]{0,120}"
                r"(?:монитор|координат|coordinate|secondary)"
            ),
            "display and work-area changes": (
                r"(?:изменен|изменени|change)[^.]{0,120}"
                r"(?:экран|монитор|рабоч[^.]{0,20}област|display)"
            ),
            "pinned mode persists and re-anchors": (
                r"(?:закрепл|pinned)[^.]{0,100}"
                r"(?:сохраня|оста|persist)[^.]{0,120}"
                r"(?:повторно|re[- ]?anchor|ближайш|nearest)"
            ),
            "repeat click unpins": (
                r"(?:повторн|second|again)[^.]{0,100}"
                r"(?:снима|unpin|откреп)"
            ),
            "manual drag does not unpin": (
                r"(?:ручн|manual)[^.]{0,100}(?:перетаск|drag)[^.]{0,100}"
                r"(?:не снима|не отключ|does not unpin)"
            ),
            "no plugin session or terminal behavior changes": (
                r"(?:плагин|plugin)[^.]{0,100}(?:сесс|session)[^.]{0,100}"
                r"(?:терминал|terminal)[^.]{0,100}"
                r"(?:не измен|не меня|не влияет|unchanged|no change)"
            ),
            "routing behavior is unchanged": (
                r"(?:маршрут|routing|route)[^.]{0,120}"
                r"(?:не измен|не меня|не влияет|unchanged|no change)"
            ),
        }
        for name, pattern in requirements.items():
            with self.subTest(name=name):
                self.assertRegex(text, pattern)

        stale_claims = (
            r"(?:pin|закреп)[^.]{0,100}"
            r"(?:только|only)[^.]{0,60}(?:left|right|лев|прав)",
            r"(?:pin|закреп)[^.]{0,100}"
            r"(?:только|only)[^.]{0,60}(?:primary|основн)",
        )
        for pattern in stale_claims:
            with self.subTest(stale_claim=pattern):
                self.assertNotRegex(text, pattern)

    def test_readme_documents_install_and_uninstall(self) -> None:
        source = read(README)
        self.assertIn("Install-Widget.ps1", source)
        self.assertRegex(source, r"(?i)uninstall")
        self.assertIn(".config\\opencode\\widget", source)
        self.assertRegex(source, r"(?i)(remove|delete).*plugin")
        self.assertRegex(source, r"(?i)backup")

    def test_readme_documents_privacy_guarantees(self) -> None:
        source = read(README).lower()
        compact = " ".join(source.split())
        self.assertIn("credentials", source)
        self.assertIn("conversation content", source)
        self.assertRegex(source, r"never (log|store|retain)")
        self.assertRegex(
            compact,
            r"sse events are reduced[^.]{0,160}"
            r"routing and status metadata needed[^.]{0,160}display/navigation",
        )
        self.assertRegex(
            compact,
            r"prompts[^.]{0,120}tool payloads[^.]{0,120}"
            r"permission resources[^.]{0,80}dropped",
        )

    def test_readme_documents_exact_switch_fallback_and_one_time_tui_restart(self) -> None:
        source = read(README).lower()
        self.assertIn("exact", source)
        self.assertIn("fallback", source)
        self.assertRegex(source, r"restart.{0,80}once|once.{0,80}restart")
        self.assertIn("tui", source)

    def test_readme_documents_open_chats_questions_and_sounds(self) -> None:
        source = read(README)
        heading = re.search(
            r"(?mi)^##\s+[^\n]*(?:open|открыт)[^\n]{0,80}"
            r"(?:questions|вопрос)[^\n]{0,80}(?:sounds|звук)[^\n]*$",
            source,
        )
        self.assertIsNotNone(heading, "README lacks the expected Russian section")
        tail = source[heading.start() :]
        following = re.search(r"(?m)^##\s+", tail[3:])
        section = tail[: following.start() + 3] if following else tail
        text = " ".join(section.lower().split())
        requirements = {
            "registered TUIs become open chats": (
                r"(?:открыт(?:ые|ых|ый) чат|чаты).{0,160}(?:tui|зарегистрирован)"
                r"|(?:tui|зарегистрирован).{0,160}(?:открыт|чаты)"
            ),
            "active or waiting subagents": (
                r"(?:active/waiting|активн(?:ые|ых)[^.\n]{0,40}ожидающ)"
                r"[^.\n]{0,80}(?:субагент|subagent|потом)"
            ),
            "question mark means a pending question": (
                r"`\?`[^.\n]{0,100}(?:ожидающ|вопрос)"
                r"|(?:ожидающ|вопрос)[^.\n]{0,100}`\?`"
            ),
            "question sound has a purpose": (
                r"question\.wav[^.\n]{0,120}(?:вопрос|question)"
            ),
            "completed sound has a purpose": (
                r"completed\.wav[^.\n]{0,120}(?:заверш|completed|work)"
            ),
            "sound is suppressed by mute": r"звук подавляется[^.\n]{0,120}mute",
            "sound is not suppressed by focus": (
                r"(?:фокус|активн(?:ое|ый) окно|active window)[^.\n]{0,120}"
                r"(?:не подавляет|не блокирует|does not suppress)"
            ),
            "question outranks busy": r"приоритет[^.\n]{0,80}`busy`",
            "finished idle records are hidden": (
                r"заверш(?:ён|ен)[^.\n]{0,80}idle[^.\n]{0,40}скр"
            ),
            "one TUI restart": (
                r"(?:од(?:ин|нократн)|1\s*раз).{0,80}(?:перезапуск|рестарт)"
                r"|(?:перезапуск|рестарт).{0,80}(?:од(?:ин|нократн)|1\s*раз)"
            ),
        }
        for name, pattern in requirements.items():
            with self.subTest(name=name):
                self.assertRegex(text, pattern, name)

        sound_bullet = re.search(
            r"(?mi)^[ \t]*-[^\n]*question\.wav[^\n]*completed\.wav[^\n]*(?:\n"
            r"[ \t]+[^\n]*)*",
            section,
        )
        self.assertIsNotNone(sound_bullet, "README lacks the combined sound bullet")
        sound_text = sound_bullet.group(0).lower()
        self.assertNotRegex(sound_text, r"permission|разреш")

        self.assertNotIn("needs permission", text)
        permission_sound = re.compile(
            r"(?:permission|разрешени)[^.\n]{0,200}"
            r"(?:звук|играет|играть|воспроизводит|звучит|play|sound)"
            r"|(?:звук|играет|играть|воспроизводит|звучит|play|sound)[^.\n]{0,200}"
            r"(?:permission|разрешени)"
            r"|(?:нужна|требуется)[^.\n]{0,40}permission"
            r"|запрос разрешения[^.\n]{0,200}(?:звук|играет|играть|звучит)"
        )
        self.assertIsNone(
            permission_sound.search(text), "README claims a permission sound"
        )

    def test_readme_documents_open_tab_lifecycle_without_history(self) -> None:
        text = " ".join(read(README).lower().split())
        requirements = {
            "open session ids": r"opensessionids",
            "all open tabs become root cards": (
                r"(?:кажд(?:ая|ая)|валидн(?:ая|ые)|every)[^.\n]{0,80}"
                r"opensessionids[^.\n]{0,120}"
                r"(?:корнев|верхнеуровн)[^.\n]{0,60}(?:карточ|card)"
            ),
            "non-current open tab is visible": (
                r"(?:втор(?:ая|ую)|друг(?:ая|ую)|не текущ(?:ая|ую)|"
                r"second|non-current)[^.\n]{0,100}"
                r"(?:открыт|видим|карточ|visible)"
            ),
            "current session is a route selection, not a list restriction": (
                r"currentsessionid[^.\n]{0,140}"
                r"(?:маршрут|выбран|точн)[^.\n]{0,120}"
                r"(?:не огранич|not restrict|не лимит)"
            ),
            "tabs disabled fallback": (
                r"(?:tabs|вкладк)[^.\n]{0,100}"
                r"(?:disabled|отключ)[^.\n]{0,100}"
                r"(?:currentsessionid|текущ(?:ая|ую) сесси)"
            ),
            "open idle remains": (
                r"idle[^.\n]{0,100}(?:оста(?:ётся|ется)|видим)"
                r"|(?:оста(?:ётся|ется)|видим)[^.\n]{0,100}idle"
            ),
            "closed idle removed": (
                r"(?:закрыт|closed)[^.\n]{0,100}idle[^.\n]{0,100}"
                r"(?:удал|исчез|remove)"
            ),
            "closed busy retained to idle": (
                r"(?:закрыт|closed)[^.\n]{0,120}"
                r"(?:busy|работ|ожида)[^.\n]{0,120}"
                r"(?:до|until)[^.\n]{0,80}idle"
            ),
            "no historical retention": (
                r"(?:"
                r"(?:не ввод|не использ|нет|отсутств)[^.\n]{0,100}"
                r"(?:истор|часов|hour|recent|недавн)"
                r"|(?:истор|часов|hour|recent|недавн)[^.\n]{0,100}"
                r"(?:не ввод|не использ|нет|отсутств)"
                r")"
            ),
        }
        for name, pattern in requirements.items():
            with self.subTest(name=name):
                self.assertRegex(text, pattern)
        current_only_patterns = (
            # Keep the explicit restriction check bilingual: an English
            # mutation must not evade the Russian contract assertions.
            r"opensessionids[^.\n]{0,100}"
            r"(?:contains|includes?)[^.\n]{0,40}only[^.\n]{0,80}"
            r"currentsessionid",
            r"opensessionids[^.\n]{0,100}only[^.\n]{0,80}"
            r"currentsessionid",
            r"only[^.\n]{0,80}currentsessionid[^.\n]{0,80}"
            r"opensessionids",
            r"opensessionids[^.\n]{0,100}"
            r"(?:содержит|включает)[^.\n]{0,40}только[^.\n]{0,80}"
            r"(?:currentsessionid|текущ(?:ая|ую)?\s*сесси)",
            r"(?:только текущ(?:ая|ую) сесси|current session only)",
        )
        for sentence in re.split(r"[.!?]", text):
            if "opensessionids" not in sentence:
                continue
            is_tabs_disabled_fallback = re.search(
                r"(?:tabs|вкладк)[^.\n]{0,40}(?:отключ|disabled)",
                sentence,
            )
            if not is_tabs_disabled_fallback and any(
                re.search(pattern, sentence) for pattern in current_only_patterns
            ):
                self.fail(
                    "README limits openSessionIDs to currentSessionID outside "
                    "the tabs-disabled compatibility fallback"
                )

    def test_readme_documents_dropdown_notifications_and_navigation_contract(self) -> None:
        text = " ".join(read(README).lower().split())
        requirements = {
            "dropdown active waiting only": (
                r"(?:список|dropdown)[^.\n]{0,160}"
                r"(?:active/waiting|активн[^.\n]{0,30}ожидающ)"
            ),
            "focus does not suppress sound": (
                r"(?:фокус|focus)[^.\n]{0,120}"
                r"(?:не подавляет|не блокирует|does not suppress)"
            ),
            "visual before both sounds": (
                r"(?:визуал|состояни|карточк)[^.\n]{0,120}"
                r"(?:раньше|до|precede)[^.\n]{0,120}"
                r"(?:question\.wav|completed\.wav|зву)"
            ),
            "click has no powershell or subprocess": (
                r"(?:клик|click)[^.\n]{0,180}"
                r"(?:не запуска|без)[^.\n]{0,80}"
                r"(?:powershell|subprocess|терминал)"
            ),
            "double click and ordinary drag": (
                r"(?:двойн|double)[^.\n]{0,100}"
                r"(?:не перемещ|no movement|ничего)[^.\n]{0,160}"
                r"(?:перетаск|drag)"
            ),
        }
        for name, pattern in requirements.items():
            with self.subTest(name=name):
                self.assertRegex(text, pattern)

    def test_readme_documents_diagnostics(self) -> None:
        source = read(README)
        for fragment in (
            "--probe",
            "--dump-state",
            "QT_QPA_PLATFORM=offscreen",
            "python -m unittest discover -s tests",
            "npm test --prefix plugin",
            "Точный переход выполнен",
            "Точный переход недоступен",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, source)
        snapshot = re.search(
            r"(?ims)^the snapshot contains\b.*?(?=\n\s*\n|(?m:^#+\s))", source
        )
        self.assertIsNotNone(snapshot, "README lacks the snapshot paragraph")
        paragraph = snapshot.group(0)
        self.assertRegex(paragraph, r"`question`[^.\n]{0,120}(?:pending|ожида)")
        self.assertIn("`tui_count`", paragraph)

    def test_requirements_use_the_supported_pyside6_range(self) -> None:
        self.assertIn("PySide6>=6.8,<7", read(REQUIREMENTS))


if __name__ == "__main__":
    unittest.main()
