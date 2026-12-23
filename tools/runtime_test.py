"""Run the released executable with an isolated user directory via a local PCK copy.

Only project settings and a test-only GDScript driver are added to the local copy.
The driver presses the loading screen's existing StartButton and captures the UI.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import uuid
import argparse
import time
import zipfile
from pathlib import Path
from pck import Pack
from mod import check_package, sha
from runtime_diagnostics import assess
import mod as workflow

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"


def config_entries(data):
    if data[:4] != b"ECFG":
        raise ValueError("Unsupported project.binary")
    count = struct.unpack_from("<I", data, 4)[0]
    position, entries = 8, {}
    for _ in range(count):
        length = struct.unpack_from("<I", data, position)[0]; position += 4
        key = data[position:position + length].decode(); position += length
        length = struct.unpack_from("<I", data, position)[0]; position += 4
        entries[key] = data[position:position + length]; position += length
    if position != len(data):
        raise ValueError("Unexpected project.binary trailing data")
    return entries


def variant_string(text):
    data = text.encode()
    return struct.pack("<II", 4, len(data)) + data + b"\0" * (-len(data) % 4)


def test(*args, **kwargs):
    from game_environment import lease
    with lease(ROOT): return _test(*args, **kwargs)


def _test(example="hello-world", *, driver_code=None, package_path=None, runtime_dir=None,
         user_args=(), required_markers=(), additional_packages=()):
    workflow.select_example(example)
    custom = package_path is not None
    if not custom and example not in ("hello-world", "feature-lab"):
        raise ValueError("Use this example's documented verifier or supply explicit custom verification inputs.")
    if custom and (driver_code is None or not required_markers or runtime_dir is None):
        raise ValueError("Custom verification needs driver_code, runtime_dir and required_markers.")
    package = Path(package_path).resolve() if custom else workflow.PACKAGE
    additional_packages = [Path(extra).resolve() for extra in additional_packages]
    for candidate in (package, *additional_packages):
        if candidate.is_relative_to(ROOT / "dist"):
            workflow.require_current_build(candidate, companion=candidate != workflow.PACKAGE)
    runtime = Path(runtime_dir).resolve() if custom else WORK / ("runtime" if example == "hello-world" else "runtime-feature-lab") / uuid.uuid4().hex[:12]
    if custom and (not runtime.is_relative_to(WORK.resolve()) or runtime.exists()):
        raise ValueError("Use a new isolated runtime directory inside .work; preserve earlier evidence.")
    if os.name != "nt":
        raise ValueError("Runtime test currently supports Windows release only")
    evidence = json.loads((WORK / "release.json").read_text(encoding="utf-8"))
    launch = runtime
    if (ROOT / 'game-compatibility.json').exists():
        from game_environment import active, ensure_runtime
        slot, environment = active(ROOT)
        if evidence.get('environmentFingerprint') != environment['fingerprint']:
            raise ValueError('Game environment changed; prepare and build before testing')
        launch = ensure_runtime(slot, environment)
    runtime.mkdir(parents=True, exist_ok=True)
    print('Runtime evidence:', runtime, flush=True)
    if sha(evidence["pck"]) != evidence["pckSha256"]:
        raise ValueError("Released PCK changed; prepare and build again")
    pack = Pack(evidence["pck"])
    if pack.version != 4:
        raise ValueError("Runtime test PCK patch supports v4 only")
    entries = config_entries(pack.read("project.binary"))
    name = "PVZHE Mod Template Test " + uuid.uuid4().hex[:12]
    entries["application/config/name"] = variant_string(name)
    entries["application/config/use_custom_user_dir"] = struct.pack("<II", 1, 0)
    driver_name = "ModTemplateTestDriver.gd"
    entries["autoload/ModTemplateTestDriver"] = variant_string("*res://" + driver_name)
    driver = b'''extends Node
var elapsed := 0.0
var started := false
var captured := false
func _process(delta):
    elapsed += delta
    if elapsed < 12.0:
        return
    if not started:
        var button = get_tree().root.find_child("StartButton", true, false)
        if button is Button and button.is_visible_in_tree() and not button.disabled:
            started = true
            print("[TemplateTest] pressing existing loading StartButton")
            button.emit_signal("pressed")
    var banner = get_tree().root.find_child("HelloModBanner", true, false)
    if banner is Label and banner.is_visible_in_tree() and not captured:
        captured = true
        capture.call_deferred()
func capture():
    await get_tree().create_timer(4.0).timeout
    await RenderingServer.frame_post_draw
    var result = get_viewport().get_texture().get_image().save_png("user://hello-world.png")
    print("[TemplateTest] visible banner screenshot result=", result)
    await get_tree().create_timer(2.0).timeout
    get_tree().quit()
'''
    if example == "feature-lab":
        driver = driver.split(b'    var banner =')[0]
    if custom:
        driver = driver_code.encode("utf-8") if isinstance(driver_code, str) else driver_code
    data = b"ECFG" + struct.pack("<I", len(entries))
    for key, value in entries.items():
        k = key.encode()
        data += struct.pack("<I", len(k)) + k + struct.pack("<I", len(value)) + value
    target = launch / pack.path.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(pack.path, target)
    with target.open("r+b") as f:
        f.seek(24); base = struct.unpack("<Q", f.read(8))[0]
        f.seek(0, 2); new_offset = f.tell(); f.write(data)
        driver_offset = f.tell(); f.write(driver)
        directory = f.tell()
        f.write(struct.pack("<I", len(pack.entries) + 1))
        for key, info in pack.entries.items():
            k = ("res://" + key).encode(); k += b"\0" * (-len(k) % 4)
            offset, size, md5 = info["offset"], info["size"], bytes.fromhex(info["md5"])
            if key == "project.binary":
                offset, size, md5 = new_offset, len(data), hashlib.md5(data).digest()
            f.write(struct.pack("<I", len(k)) + k + struct.pack("<QQ", offset - base, size) + md5 + struct.pack("<I", 0))
        k = ("res://" + driver_name).encode(); k += b"\0" * (-len(k) % 4)
        f.write(struct.pack("<I", len(k)) + k + struct.pack("<QQ", driver_offset - base, len(driver))
                + hashlib.md5(driver).digest() + struct.pack("<I", 0))
        f.seek(32); f.write(struct.pack("<Q", directory))
    # Reparse/check the patched entry before starting the host.
    if Pack(target).read("project.binary") != data:
        raise ValueError("Test pack verification failed")
    (runtime / driver_name).write_bytes(driver)
    if launch != runtime:
        from runtime_storage import archive_pack
        replay = archive_pack(target, pack.path, runtime, base_sha=evidence['pckSha256'], retain=True)
        if replay is None: raise ValueError('Cannot record reproducible test PCK')
        from game_environment import save
        save(runtime / 'pack-replay.json', replay)
    userdata = Path(os.environ["APPDATA"]) / "Godot/app_userdata" / name
    (runtime / "userdata-path.txt").write_text(str(userdata), encoding="utf-8")
    mods = userdata / "Mods"
    mods.mkdir(parents=True, exist_ok=True)
    package_manifest = check_package(package)
    shutil.copyfile(package, mods / package.name)
    manifest = package_manifest if custom else workflow.manifest()
    if additional_packages and not custom:
        raise ValueError("Additional packages require an explicit custom scenario")
    enabled_ids = [manifest["id"]]
    package_names = {package.name.casefold()}
    companion_identity = []
    for extra in additional_packages:
        extra_manifest = check_package(extra)
        if extra_manifest["id"] in enabled_ids or extra.name.casefold() in package_names:
            raise ValueError("Duplicate Mod ID/package filename in custom scenario")
        shutil.copyfile(extra, mods / extra.name)
        enabled_ids.append(extra_manifest["id"])
        package_names.add(extra.name.casefold())
        companion_identity.append(dict(modId=extra_manifest["id"],packageSha256=sha(extra)))
    state = mods / "enabled_mods.json"
    previous = state.read_bytes() if state.exists() else None
    log = runtime / "game.log"
    original_exe = Path(evidence["pck"]).with_suffix(".exe")
    if not original_exe.exists():
        raise FileNotFoundError("Expected game executable beside PCK with same basename")
    exe = target.with_suffix(".exe")
    if launch == runtime: shutil.copyfile(original_exe, exe)
    for folder in original_exe.parent.glob("data_*"):
        if folder.is_dir():
            for dll, identity in evidence["assemblies"].items():
                source = folder / dll
                if source.exists() and sha(source) != identity["sha256"]:
                    raise ValueError(f"Released assembly changed: {dll}; prepare and build again")
            if launch == runtime: shutil.copytree(folder, target.parent / folder.name, dirs_exist_ok=True)
    try:
        state.write_text(json.dumps({"schemaVersion": 2, "enabledIds": enabled_ids, "preferredOrder": enabled_ids}), encoding="utf-8")
        if log.exists():
            log.unlink()
        command = [str(exe), "--rendering-driver", "opengl3", "--windowed", "--resolution", "800x450",
                   "--quit-after", "3600", "--log-file", str(log)]
        if example == "feature-lab":
            command += ["--", "--feature-lab-test"]
        if custom and user_args:
            command += ["--", *user_args]
        print("Custom verification: identity-bound package, host-error gate and required results." if custom else
              "Test driver presses the existing loading StartButton; " +
              ("FeatureLab verifies UI, battle and settings." if example == "feature-lab" else
               "captures the banner, then exits."), flush=True)
        print("Starting released game with isolated data:", userdata, flush=True)
        with zipfile.ZipFile(package) as archive:
            binary_hash = hashlib.sha256(archive.read(manifest["runtimeAssembly"])).hexdigest()
        identity = {"pckSha256": evidence["pckSha256"], "assemblies": evidence["assemblies"],
                    "packageSha256": sha(package), "runtimeBinarySha256": binary_hash,
                    "driverSha256": hashlib.sha256(driver).hexdigest(), "command": command,
                    "requiredMarkers": list(required_markers), "userdata": str(userdata), "additionalPackages": companion_identity}
        shutil.copyfile(package, runtime / package.name)
        workflow.write_json(runtime / "identity.json", identity)
        if custom:
            with (runtime / "stdout.log").open("w", encoding="utf-8") as output:
                with subprocess.Popen(command, cwd=exe.parent, stdout=output, stderr=subprocess.STDOUT) as proc:
                    deadline = time.monotonic() + 120
                    reason = None
                    while proc.poll() is None:
                        time.sleep(.25)
                        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
                        errors = assess(text)["errors"]
                        if errors or time.monotonic() > deadline:
                            reason = errors[0] if errors else "Runtime deadline exceeded"
                            proc.terminate()
                            break
                    try:
                        code = proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        code = proc.wait()
            for screenshot in userdata.glob("*.png"):
                shutil.copyfile(screenshot, runtime / screenshot.name)
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            report = assess(text, required_markers)
            report.update(exitCode=code, stoppedBecause=reason)
            report["passed"] = report["passed"] and code == 0 and reason is None
            workflow.write_json(runtime / "assessment.json", report)
            if not report["passed"]:
                raise ValueError(f"Custom verification failed; inspect {runtime / 'assessment.json'}")
            return runtime
        with (runtime / "stdout.log").open("w", encoding="utf-8") as output:
            subprocess.run(command, cwd=exe.parent, stdout=output, stderr=subprocess.STDOUT, timeout=120, check=True)
        subprocess.run([sys.executable, str(ROOT / "tools/mod.py"), "verify", "--example", example,
                        "--log", str(log)], cwd=ROOT, check=True)
        shutil.copyfile(workflow.DIST / "verification.json", runtime / "assessment.json")
        screenshots = ("hello-world",) if example == "hello-world" else ("ui-dialog", "level-browser", "battle-hud")
        for name in screenshots:
            screenshot = userdata / (name + ".png")
            if not screenshot.is_file():
                raise FileNotFoundError("Missing current test screenshot: " + str(screenshot))
            shutil.copyfile(screenshot, workflow.DIST / screenshot.name)
            shutil.copyfile(screenshot, runtime / screenshot.name)
        if example == "feature-lab":
            persistence_log = runtime / "persistence.log"
            second_command = command.copy()
            second_command[second_command.index("--log-file") + 1] = str(persistence_log)
            second_command[-1] = "--feature-lab-persistence"
            with (runtime / "persistence-stdout.log").open("w", encoding="utf-8") as output:
                subprocess.run(second_command, cwd=exe.parent, stdout=output, stderr=subprocess.STDOUT, timeout=120, check=True)
            text = persistence_log.read_text(encoding="utf-8", errors="replace")
            if f"[Mod:{manifest['id']}] LAB_PERSIST_PASS:" not in text:
                raise ValueError("Settings persistence was not observed after process restart")
            report_path = workflow.DIST / "verification.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if f"[Mod:{manifest['id']}] HELLO_BINARY: {report['runtimeBinarySha256']}" not in text:
                raise ValueError("Persistence test binary does not match the current package")
            report["settingsRestartVerified"] = True
            report["persistenceLogSha256"] = sha(persistence_log)
            workflow.write_json(report_path, report)
            print("PASS: settings survived a second real game process (bool=false, restart int=75)")
    finally:
        if previous is None:
            state.unlink(missing_ok=True)
        else:
            state.write_bytes(previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", choices=("hello-world", "feature-lab"), default="hello-world")
    args = parser.parse_args()
    lock = WORK / ("runtime" if args.example == "hello-world" else "runtime-feature-lab") / "test.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SystemExit(f"Another runtime test is active. If interrupted, confirm the test process exited before removing {lock}.")
    try:
        test(args.example)
    finally:
        os.close(handle)
        lock.unlink(missing_ok=True)
