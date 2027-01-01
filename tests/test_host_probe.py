"""Exercise reflection discovery using a tiny assembly, without game files."""
import io
import json
import sys
import zipfile
from unittest.mock import patch
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import mod


@unittest.skipUnless(shutil.which("dotnet"), "HostProbe integration requires the .NET SDK")
class HostProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sdks = subprocess.run(["dotnet", "--list-sdks"], check=True, capture_output=True,
                              text=True, encoding="utf-8", errors="replace").stdout
        if not any(line.lstrip().startswith("10.") for line in sdks.splitlines()):
            raise unittest.SkipTest("HostProbe integration requires the .NET 10 SDK")
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        # An isolated output also avoids contending with a development/runtime build.
        cls.probe = cls.folder / "probe"
        shutil.copytree(ROOT / "tools/HostProbe", cls.probe,
                        ignore=shutil.ignore_patterns("bin", "obj"))
        cls.fixture = cls.folder / "fixture"
        cls.fixture.mkdir()
        (cls.fixture / "Fixture.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            '<TargetFramework>net10.0</TargetFramework>'
            '<AssemblyName>PlantsVsZombies</AssemblyName>'
            '</PropertyGroup></Project>', encoding="utf-8")
        (cls.fixture / "Types.cs").write_text("""
namespace PVZHE.ModEditor.ModSystem {
    public interface IXWModRuntimeEntry {}
    public class XWModRuntimeApi { public const int CurrentVersion = 3; }
    public class XWModManifest { public const int CurrentSchemaVersion = 3; }
    public static class ModLoader {
        public static bool ValidatePackageArchive(string path, out object manifest, out object info, out string reason) {
            manifest = info = null;
            reason = "fixture rejected the archive";
            return !path.EndsWith("blocked.pmod");
        }
    }
}
public enum SampleKind { First = 2, Second = 7 }
public class ProbeExample {
    public static double Optional(int count = 3, bool ready = true) => count;
    public void References(out int result, ref string text) { result = 1; }
    public void NullValue(string text = null) {}
}
""", encoding="utf-8")
        for project in (cls.probe / "HostProbe.csproj", cls.fixture / "Fixture.csproj"):
            subprocess.run(["dotnet", "build", str(project), "-c", "Release", "--nologo"],
                           check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
        cls.executable = cls.probe / "bin/Release/net10.0/HostProbe.dll"
        cls.references = cls.fixture / "bin/Release/net10.0"

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def query(self, *args):
        result = subprocess.run(["dotnet", str(self.executable), str(self.references), *args],
                                check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return json.loads(result.stdout)

    def test_detects_host_runtime_from_assembly_reference(self):
        self.assertEqual(self.query()["runtimeMajor"], 10)

    def test_release_archive_check_uses_host_verdict_and_diagnostic(self):
        for name, code in (("ok.pmod", 0), ("blocked.pmod", 1)):
            result = subprocess.run(["dotnet", str(self.executable), str(self.references),
                                     "--validate-archive", str(self.folder / name)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, code)
            if code:
                self.assertIn("fixture rejected the archive", result.stderr)

    def test_method_details_distinguish_static_defaults_and_reference_parameters(self):
        entry = self.query("--types", "ProbeExample")[0]
        self.assertTrue(any("Optional" in method for method in entry["methods"]))
        methods = {method["name"]: method for method in entry["methodDetails"]}
        optional = methods["Optional"]
        self.assertTrue(optional["isStatic"])
        self.assertEqual([p["name"] for p in optional["parameters"]], ["count", "ready"])
        self.assertEqual([p["defaultValue"] for p in optional["parameters"]], ["3", "True"])
        self.assertTrue(all(p["isOptional"] for p in optional["parameters"]))
        self.assertTrue(methods["NullValue"]["parameters"][0]["hasDefaultValue"])
        self.assertIsNone(methods["NullValue"]["parameters"][0]["defaultValue"])
        references = methods["References"]
        self.assertFalse(references["isStatic"])
        self.assertTrue(references["parameters"][0]["isOut"])
        self.assertFalse(references["parameters"][1]["isOut"])
        self.assertEqual(references["parameters"][1]["type"], "System.String&")

    def test_review_does_not_load_dependencies(self):
        sample = self.folder / "library"
        sample.mkdir()
        (sample / "Library.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework>'
            '</PropertyGroup></Project>', encoding="utf-8")
        (sample / "Library.cs").write_text("""
public static class Sample {
    public static System.Net.Http.HttpClient MakeClient() => new();
    public static void StartTool() => System.Diagnostics.Process.Start("example");
    public static System.Reflection.Assembly Open(byte[] data) => System.Reflection.Assembly.Load(data);
    [System.Runtime.InteropServices.DllImport("test-only")]
    public static extern void Example();
}
""", encoding="utf-8")
        subprocess.run(["dotnet", "build", str(sample), "-c", "Release"], check=True, capture_output=True)
        path = self.folder / "sample package.pmod"
        with patch.object(mod, "PROBE", self.executable):
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(self.references / "PlantsVsZombies.dll", "Runtime/Entry.dll")
                z.writestr("notes.txt", "System.Net.Http.HttpClient https://example.org")
            mod.review(path, True)
            with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
                z.write(sample / "bin/Release/net10.0/Library.dll", "libs/helper.DLL")
                z.writestr("extras/setup.msi", b"fixture")
                z.writestr("extras/example.gd", b"fixture")
            with patch("sys.stderr", new_callable=io.StringIO) as log:
                mod.review(path, False)
                for label in ("网络通信", "0.36.0", "0.35.1", "0.35.0", "动态加载", "安装更新", "原生调用", "外部程序", "动态脚本",
                              "libs/helper.DLL", "test-only!Example"):
                    self.assertIn(label, log.getvalue())
                with self.assertRaisesRegex(ValueError, "compatibility warning"):
                    mod.review(path, True)

    def test_no_dll_reports_scope_and_fails_only_in_strict_mode(self):
        path = self.folder / "resources.pmod"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("assets/", "")
            z.writestr("assets/text.txt", "System.Net.Http.HttpClient")
        with patch.object(mod, "PROBE", self.executable), patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("sys.stderr", new_callable=io.StringIO) as log:
            mod.review(path, False)
            self.assertIn("files=1, DLLs=0", out.getvalue())
            self.assertIn("warnings=1", out.getvalue())
            self.assertIn("未发现 DLL", log.getvalue())
            self.assertNotIn("网络通信", log.getvalue())
            with self.assertRaisesRegex(ValueError, "compatibility warning"):
                mod.review(path, True)

    def test_invalid_dll_reports_package_path_without_unhandled_exception(self):
        path = self.folder / "broken.pmod"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("nested/broken.DLL", b"MZ-broken")
        result = subprocess.run(["dotnet", str(self.executable), "--inventory", str(path)],
                                capture_output=True, text=True, errors="replace")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nested/broken.DLL", result.stderr)
        self.assertNotIn("Unhandled exception", result.stderr)

    @unittest.skipUnless(sys.platform == "win32", "Windows native DLL fixture")
    def test_native_library_is_a_warning_but_cannot_be_the_managed_entry(self):
        path = self.folder / "mixed.pmod"
        native = Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(native, "libs/native.dll")
            z.write(self.references / "PlantsVsZombies.dll", "Runtime/Entry.dll")
        with patch.object(mod, "PROBE", self.executable), patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("sys.stderr", new_callable=io.StringIO) as log:
            mod.review(path, False, entry="Runtime/Entry.dll")
            self.assertIn("managed=1, native=1", out.getvalue())
            self.assertIn("原生调用", log.getvalue())
            self.assertIn("libs/native.dll", log.getvalue())
            with self.assertRaisesRegex(ValueError, "compatibility warning"):
                mod.review(path, True)
            with self.assertRaisesRegex(ValueError, "managed runtime"):
                mod.review(path, False, entry="libs/native.dll")

    def test_member_filter_limits_large_type_output(self):
        entry = self.query("--types", "ProbeExample", "--member", "optIONAL")[0]
        self.assertEqual([m["name"] for m in entry["methodDetails"]], ["Optional"])
        self.assertEqual(len(entry["methods"]), 1)
        self.assertFalse(entry["fields"])

    def test_enum_values_and_partial_name_discovery(self):
        entry = self.query("--types", "SampleKind")[0]
        self.assertEqual(entry["enumValues"], {"First": 2, "Second": 7})
        discovery = self.query("--find-types", "probeEXAMPLE")
        self.assertEqual(discovery["loaderErrors"], [])
        self.assertEqual([t["name"] for t in discovery["matches"]], ["ProbeExample"])
        self.assertFalse(self.query("--types", "MissingType")[0]["present"])


if __name__ == "__main__":
    unittest.main()
