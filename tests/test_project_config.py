import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mod


class ProjectConfigTests(unittest.TestCase):
    def write_config(self, root, **changes):
        value = {"schemaVersion": 1, "project": "src/MyMod/MyMod.csproj", "assemblyName": "MyMod"}
        value.update(changes)
        (root / "mod-project.json").write_text(json.dumps(value), encoding="utf-8")

    def test_default_and_feature_lab_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.multiple(mod, ROOT=root, EXAMPLE="hello-world"):
                self.assertEqual(mod.build_target(), (root / "src/HelloMod/HelloMod.csproj", "HelloMod"))
                (root / "mod-project.json").write_text("invalid", encoding="utf-8")
                with self.assertRaises(ValueError):
                    mod.build_target()
            with patch.multiple(mod, ROOT=root, EXAMPLE="feature-lab"):
                self.assertEqual(mod.build_target(), (root / "examples/FeatureLab/FeatureLab.csproj", "FeatureLab"))

    def test_invalid_config_never_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "src/MyMod/MyMod.csproj"
            project.parent.mkdir(parents=True)
            project.write_text("<Project />")
            with patch.multiple(mod, ROOT=root, EXAMPLE="hello-world"):
                for changes in ({"schemaVersion": True}, {"schemaVersion": 2}, {"extra": "ignored?"},
                                {"project": "../outside.csproj"}, {"project": str(project)},
                                {"project": "missing.csproj"}, {"assemblyName": "../Host"},
                                {"assemblyName": "GodotSharp"}, {"assemblyName": "PlantsVsZombies"},
                                {"assemblyName": "MyMod.dll"}, {"assemblyName": ""}):
                    self.write_config(root, **changes)
                    with self.subTest(changes=changes), self.assertRaises(ValueError):
                        mod.build_target()
                self.write_config(root)
                self.assertEqual(mod.build_target(), (project, "MyMod"))

    def test_prepared_framework(self):
        for tfm in ("net9.0", "net10.0"):
            with patch.object(mod, "verify_references", return_value={"targetFramework": tfm}):
                self.assertEqual(mod.game_framework(), tfm)
        for evidence in ({}, {"targetFramework": "net11.0"}):
            with patch.object(mod, "verify_references", return_value=evidence), self.assertRaises(ValueError):
                mod.game_framework()

    def test_optional_post_id(self):
        base = dict(id="test.local", name="Test", author="Dev", version="1.0.0")
        mod.validate_metadata(base)
        mod.validate_metadata(dict(base, postId=""), release=True)
        mod.validate_metadata(dict(base, postId="121"))
        for value in (None, 121, False, " ", "0", "01", "１２", "1 ", "1\n", "https://www.pvzhe.com/mods/121"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "postId"):
                mod.validate_metadata(dict(base, postId=value))

    def test_network_review_matches_client_types_not_host_metadata_or_generic_game_apis(self):
        from mod_review import findings
        clients = ["Godot.HttpRequest", "Godot.WebSocketPeer", "Godot.PacketPeerUdp",
                   "System.Net.Sockets.TcpClient", "System.Net.Http.HttpClient"]
        item = dict(File="Runtime/ModAssembly.dll", Imports=[],
                    Symbols=clients + ["Godot.MultiplayerApi", "Godot.Node", "XWModManifest::get_PostId"])
        self.assertCountEqual(list(findings([], [item])),
                              [(item["File"], "网络通信", client) for client in clients])

    def test_host_validation_is_release_specific_and_independent_of_strict_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.pmod"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("entry.dll", b"fixture")
            inventory = json.dumps([dict(File="entry.dll", Symbols=[], Imports=[])])
            with patch.object(mod, "run", return_value=inventory) as run:
                mod.review(path, True)  # independent inspection
                mod.review(path, True, release={"validatePackageArchive": False})
                self.assertEqual(run.call_count, 2)
                mod.review(path, False, release={"validatePackageArchive": True})
                run.assert_called_with("dotnet", mod.PROBE, mod.WORK / "references",
                                       "--validate-archive", path.resolve())

    def test_build_packages_selected_assembly_and_records_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "src/MyMod/MyMod.csproj"
            project.parent.mkdir(parents=True)
            project.write_text("<Project />")
            self.write_config(root)
            output = project.parent / "bin/Release/net10.0/MyMod.dll"
            output.parent.mkdir(parents=True)
            output.write_bytes(b"MZ-selected-assembly")
            stale = project.parent / "bin/Release/net9.0/MyMod.dll"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"MZ-old-game-build")
            wrong = root / "src/HelloMod/bin/Release/net10.0/HelloMod.dll"
            wrong.parent.mkdir(parents=True)
            wrong.write_bytes(b"MZ-wrong-default")
            manifest = {"id": "test.project", "name": "Project", "author": "Tester", "version": "0.1.0",
                        "runtimeAssembly": "Runtime/ModAssembly.dll", "runtimeEntryType": "MyMod.Entry"}
            dist = root / "dist"
            package = dist / "test.project.pmod"
            clean = json.dumps([dict(File=manifest["runtimeAssembly"], Symbols=[], Imports=[])])
            with patch.multiple(mod, ROOT=root, DIST=dist, PACKAGE=package, EXAMPLE="hello-world"), \
                    patch.object(mod, "manifest", return_value=manifest), \
                    patch.object(mod, "verify_references", return_value={"targetFramework": "net10.0"}), \
                    patch.object(mod, "probe_build"), patch.object(mod, "run", return_value=clean) as run:
                mod.build(SimpleNamespace())
                self.assertEqual(run.call_args_list[0].args[2], project)
                with zipfile.ZipFile(package) as archive:
                    self.assertEqual(set(archive.namelist()), {"mod.json", "Runtime/ModAssembly.dll"})
                    self.assertEqual(archive.read("Runtime/ModAssembly.dll"), b"MZ-selected-assembly")
                info = json.loads((dist / "build-info.json").read_text(encoding="utf-8"))
                self.assertEqual(info["assemblyName"], "MyMod")
                self.assertEqual(info["project"], "src/MyMod/MyMod.csproj")
                original = package.read_bytes()
                output.write_bytes(b"MZ-next")
                run.return_value = json.dumps([dict(File=manifest["runtimeAssembly"],
                                                    Symbols=["System.Net.Http.HttpClient"], Imports=[])])
                with self.assertRaisesRegex(ValueError, "compatibility warning"):
                    mod.build(SimpleNamespace(strict=True, release=True))
                self.assertEqual(package.read_bytes(), original)
                self.assertEqual(json.loads((dist / "build-info.json").read_text()), info)
                for action in (mod.check, mod.install, mod.verify):
                    with self.subTest(action=action.__name__), self.assertRaisesRegex(ValueError, "Latest build"):
                        action(SimpleNamespace(release=True, strict=True, mods_dir=root / "installed"))
                self.assertFalse((root / "installed").exists())
                # Release identity checks must not opt into strict dependency review.
                mod.build(SimpleNamespace(release=True))
                mod.check(SimpleNamespace(release=True))
                with self.assertRaisesRegex(ValueError, "compatibility warning"):
                    mod.check(SimpleNamespace(release=True, strict=True))
                run.return_value = clean
                mod.build(SimpleNamespace(strict=True))
                mod.check(SimpleNamespace(strict=True, release=True))
                self.assertNotEqual(package.read_bytes(), original)
                mod.require_current_build(dist / "companion.pmod", companion=True)
                package.write_bytes(original)
                with self.assertRaisesRegex(ValueError, "last successful build"):
                    mod.install(SimpleNamespace(mods_dir=root / "installed"))
                with self.assertRaisesRegex(ValueError, "last successful build"):
                    mod.require_current_build(package, companion=True)
                output.write_bytes(b"invalid")
                with self.assertRaisesRegex(ValueError, "missing managed assembly"):
                    mod.build(SimpleNamespace())
                self.assertEqual(package.read_bytes(), original)
                self.assertFalse(package.with_suffix(".tmp").exists())

    def test_invalid_manifest_blocks_runtime_before_creating_test_data(self):
        import runtime_test
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mod").mkdir()
            source = root / "mod/mod.json"
            source.write_text("{}")
            with patch.multiple(mod, ROOT=root, DIST=root / "dist", PACKAGE=mod.PACKAGE, EXAMPLE="hello-world"), \
                    patch.object(runtime_test, "ROOT", root), patch.object(runtime_test, "WORK", root / ".work"), \
                    patch.object(sys, "argv", ["mod.py", "build"]):
                with self.assertRaisesRegex(ValueError, "id"):
                    mod.main()
                source.write_text(json.dumps(dict(id="my.test", name="Demo", author="Dev", version="1.0.0")))
                with self.assertRaisesRegex(ValueError, "Latest build"):
                    runtime_test._test()
                self.assertFalse((root / ".work").exists())
                mod.require_current_build(root / "dist/feature-lab/feature-lab.pmod")


if __name__ == "__main__":
    unittest.main()
