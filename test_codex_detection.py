"""Local Codex discovery tests with simulated installations and no CLI activity."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import codex_bridge


class WindowsDiscovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.project = self.base / "workspace"
        self.project.mkdir()
        self.env = {
            "LOCALAPPDATA":str(self.base/"Local"), "APPDATA":str(self.base/"Roaming"),
            "PROCESSOR_ARCHITECTURE":"AMD64", "PROCESSOR_ARCHITEW6432":"",
            "PATH":str(self.project)
        }
        self.enterContext(patch.dict(os.environ,self.env))
        self.enterContext(patch.object(Path,"home",return_value=self.base))
        self.enterContext(patch.object(codex_bridge,"__file__",str(self.project/"codex_bridge.py")))
        self.enterContext(patch("codex_bridge.system_powershell",return_value=self.base/"System32/powershell.exe"))
        self.run = self.enterContext(patch("codex_bridge.subprocess.run"))
        self.addCleanup(codex_bridge.verify_windows_binary.cache_clear)

    def install(self, path):
        target = self.base/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(b"simulated executable")
        return target

    def test_versioned_extension_without_path(self):
        self.install(".vscode/extensions/openai.chatgpt-26.9.123-win32-x64/bin/windows-x86_64/codex.exe")
        newest = self.install(".vscode/extensions/openai.chatgpt-26.10.12-win32-x64/bin/windows-x86_64/codex.exe")
        self.install(".vscode/extensions/other.chatgpt-90.1.1-win32-x64/bin/windows-x86_64/codex.exe")
        self.assertEqual(codex_bridge.windows_binary(),str(newest))
        self.assertEqual(codex_bridge.windows_binary(),str(newest))
        self.run.assert_called_once()
        command = self.run.call_args.args[0]
        options = self.run.call_args.kwargs
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertIn("-NoProfile",command)
        self.assertIn("Get-AuthenticodeSignature",command[-1])
        self.assertNotIn(str(newest),command[-1])
        self.assertEqual(options["env"]["JOBPILOT_VERIFY_EXE"],str(newest))
        self.assertTrue(options["check"])
        newest.write_bytes(b"updated simulated executable")
        self.assertEqual(codex_bridge.windows_binary(),str(newest))
        self.assertEqual(self.run.call_count,2)

    def test_unverified_install_falls_back_to_verified_extension(self):
        self.install("Local/Microsoft/WinGet/Links/codex.exe")
        fallback = self.install(".vscode/extensions/openai.chatgpt-26.10.1-win32-x64/bin/windows-x86_64/codex.exe")
        self.run.side_effect=[subprocess.CalledProcessError(1,"signature failed"),Mock()]
        self.assertEqual(codex_bridge.windows_binary(),str(fallback))
        self.assertEqual(self.run.call_count,2)

    def test_project_executable_and_shell_wrappers_are_ignored(self):
        self.install("workspace/codex.exe")
        self.install("Roaming/npm/codex.cmd")
        self.install("Local/Microsoft/WinGet/Links/codex.ps1")
        self.install(".vscode/extensions/openai.chatgpt-26.10.1-win32-x64-patched/bin/windows-x86_64/codex.exe")
        self.assertIsNone(codex_bridge.windows_binary())
        self.run.assert_not_called()

    def test_signed_installer_and_npm_paths(self):
        standalone = self.install("Local/Programs/OpenAI/Codex/bin/codex.exe")
        npm = self.install("Roaming/npm/node_modules/@openai/codex/node_modules/@openai/"
                           "codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        self.assertEqual(codex_bridge.windows_binary(),str(standalone))
        standalone.unlink()
        self.assertEqual(codex_bridge.windows_binary(),str(npm))

    def test_signature_failure_prevents_cli_execution(self):
        self.install("Local/Programs/OpenAI/Codex/bin/codex.exe")
        self.run.side_effect=subprocess.TimeoutExpired("signature verification",15)
        with patch("codex_bridge.binary",side_effect=codex_bridge.windows_binary):
            ready,message=codex_bridge.status()
        self.assertFalse(ready)
        self.assertIn("verified",message)
        self.run.assert_called_once()

    def test_only_simulated_supported_login_and_flags_are_ready(self):
        executable=self.install("Local/Microsoft/WinGet/Links/codex.exe")
        self.run.side_effect=[
            Mock(returncode=0, stdout=b"Logged in using ChatGPT"),
            Mock(returncode=0, stdout=b"--ephemeral --ignore-user-config --output-schema")
        ]
        with patch("codex_bridge.binary",return_value=str(executable)):
            ready,_=codex_bridge.status()
        self.assertTrue(ready)
        self.assertEqual([c.args[0][1:] for c in self.run.call_args_list],[["login","status"],["exec","--help"]])


if __name__=="__main__":
    unittest.main()
