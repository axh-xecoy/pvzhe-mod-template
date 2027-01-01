"""Player workflow. All paths are resolved independently of the current directory."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from pck import Pack, safe_path
from game_cache import GameCache
from manifest_policy import EXAMPLE_IDS, validate_metadata

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
DIST = ROOT / "dist"
PACKAGE = DIST / "hello-world.pmod"
PROBE = ROOT / "tools/HostProbe/bin/Release/net10.0/HostProbe.dll"
EXAMPLE = "hello-world"
EXAMPLE_DIRS = {"feature-lab": "FeatureLab", "super-gatling": "SuperGatling", "drag-layout": "DragLayout"}


def select_example(name, *, for_build=False):
    global EXAMPLE, DIST, PACKAGE
    if name != "hello-world" and name not in EXAMPLE_DIRS:
        raise ValueError(f"Unknown example: {name}")
    EXAMPLE = name
    DIST = ROOT / "dist" if name == "hello-world" else ROOT / "dist" / name
    PACKAGE = DIST / (name + ".pmod")
    if for_build:
        # Parse the manifest after recording this attempt, including invalid edits.
        return
    path = source_root() / "mod.json"
    if path.exists():
        metadata = json.loads(path.read_text(encoding="utf-8"))
        validate_metadata(metadata)
        PACKAGE = package_path(metadata)


def package_path(metadata):
    name = EXAMPLE if metadata["id"] in EXAMPLE_IDS else metadata["id"]
    return DIST / (name + ".pmod")


def source_root():
    return ROOT / "mod" if EXAMPLE == "hello-world" else ROOT / "examples" / EXAMPLE_DIRS[EXAMPLE] / "mod"


def build_target():
    """Optional player project selection; bundled examples remain independent."""
    if EXAMPLE in EXAMPLE_DIRS:
        folder = EXAMPLE_DIRS[EXAMPLE]
        return ROOT / "examples" / folder / (folder + ".csproj"), folder
    config_path = ROOT / "mod-project.json"
    if not config_path.exists():
        return ROOT / "src/HelloMod/HelloMod.csproj", "HelloMod"
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if (not isinstance(config, dict) or set(config) != {"schemaVersion", "project", "assemblyName"}
            or type(config["schemaVersion"]) is not int or config["schemaVersion"] != 1):
        raise ValueError("mod-project.json requires schemaVersion=1, project and assemblyName")
    project_value, assembly = config["project"], config["assemblyName"]
    if not isinstance(project_value, str):
        raise ValueError("Project must be a repository-relative .csproj path")
    project = (ROOT / safe_path(project_value)).resolve()
    if not project.is_relative_to(ROOT.resolve()) or project.suffix.lower() != ".csproj" or not project.is_file():
        raise ValueError("Project must be an existing repository-relative .csproj file")
    if (not isinstance(assembly, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", assembly)
            or assembly.casefold() in {"godotsharp", "plantsvszombies"}):
        raise ValueError("Invalid/reserved assemblyName; use the project's AssemblyName without .dll")
    if assembly.lower().endswith(".dll"):
        raise ValueError("assemblyName must not include .dll")
    return project, assembly


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(*args, capture=False):
    result = subprocess.run([str(a) for a in args], check=False, text=True,
                            encoding="utf-8", cwd=ROOT, capture_output=capture)
    if result.returncode:
        if capture:
            print(result.stderr, file=sys.stderr)
        result.check_returncode()
    return result.stdout if capture else None


def checked_framework(tfm):
    """Only allow known TFMs in MSBuild input and output paths."""
    if tfm not in ("net9.0", "net10.0"):
        raise ValueError("Missing or unsupported game target framework. Run prepare again.")
    return tfm


def game_framework():
    return checked_framework(verify_references().get("targetFramework"))


def probe_build():
    run("dotnet", "build", ROOT / "tools/HostProbe", "-c", "Release", "--nologo")


def prepare(args):
    global WORK
    from game_environment import install, save as save_environment
    if getattr(args, 'analyze_only', False):
        if not args.game_dir: raise ValueError('--analyze-only requires a supplied release directory')
        from game_environment import inspect
        candidate = inspect(args.game_dir, args.pck)
        report = WORK / 'release-analysis' / candidate['fingerprint']
        print('Maintainer analysis only; active game and references remain unchanged:', report)
        save_environment(report / 'release-manifest.json', candidate)
        # Analyze interfaces without replacing the active game's references or evidence.
        old_work = WORK
        WORK = report
        try: return _prepare(args)
        finally: WORK = old_work
    source = args.game_dir or ROOT / '.game/current'
    slot, environment, reused = install(ROOT, source, args.pck)
    old_report = WORK / 'release.json'
    if old_report.exists():
        previous = json.loads(old_report.read_text(encoding='utf-8'))
        if previous.get('environmentFingerprint') != environment['fingerprint']:
            archive = WORK / 'prepare-history' / sha(old_report)
            archive.mkdir(parents=True, exist_ok=True)
            for name in ('release.json','api.json','pck-index.json'):
                if (WORK / name).exists(): shutil.copyfile(WORK / name, archive / name)
    print('Reusing verified .game/current' if reused else 'Installed .game/current; at most one previous release in .game/old')
    from types import SimpleNamespace
    from game_environment import lease, active
    with lease(ROOT):
        if active(ROOT)[1]['fingerprint'] != environment['fingerprint']: raise ValueError('Environment switched during preparation')
        return _prepare(SimpleNamespace(game_dir=str(slot), pck=str(slot / environment['pck']), environment=environment))


def _prepare(args):
    game = Path(args.game_dir).resolve()
    packs = list(game.glob("*.pck"))
    if args.pck:
        pck = Path(args.pck).resolve()
    elif len(packs) == 1:
        pck = packs[0]
    else:
        raise ValueError("Specify --pck when the game directory does not contain exactly one PCK")
    pack = Pack(pck)
    refs = WORK / "references"
    refs.mkdir(parents=True, exist_ok=True)
    identities = {}
    for name in ("PlantsVsZombies.dll", "GodotSharp.dll"):
        matches = list(game.glob(f"data_*/{name}"))
        if len(matches) == 1:
            source = matches[0]
            shutil.copyfile(source, refs / name)
            origin = str(source)
        elif not matches:
            candidates = [p for p in pack.entries if Path(p).name == name]
            if len(candidates) != 1:
                raise ValueError(f"Cannot uniquely locate {name} in release or PCK")
            (refs / name).write_bytes(pack.read(candidates[0]))
            origin = "res://" + candidates[0]
        else:
            raise ValueError(f"Multiple release assemblies: {name}")
        identities[name] = {"origin": origin, "sha256": sha(refs / name)}
    probe_build()
    api = json.loads(run("dotnet", PROBE, refs, capture=True))
    if api["schemaVersion"] < 3 or api["runtimeApiVersion"] < 1:
        raise ValueError("Released Mod API is incompatible with this template")
    tfm = checked_framework(f"net{api['runtimeMajor']}.0")
    (refs / "TargetFramework.props").write_text(
        f"<Project><PropertyGroup><TargetFramework>{tfm}</TargetFramework></PropertyGroup></Project>\n",
        encoding="utf-8")
    write_json(WORK / "api.json", api)
    write_json(WORK / "pck-index.json", {"format": pack.version, "engine": pack.engine, "entries": pack.entries})
    # project.binary is sufficient for later inspection of user directory settings.
    if "project.binary" in pack.entries:
        (WORK / "release").mkdir(parents=True, exist_ok=True)
        (WORK / "release/project.binary").write_bytes(pack.read("project.binary"))
    release = {"gameDir": str(game), "pck": str(pck),
               "pckSha256": sha(pck), "engine": pack.engine, "pckFormat": pack.version,
               "entryCount": len(pack.entries), "targetFramework": tfm, "assemblies": identities}
    if getattr(args, 'environment', None):
        release.update(environmentRoot=str(game), environmentFingerprint=args.environment['fingerprint'])
    write_json(WORK / "release.json", release)
    cache = GameCache(WORK, json.loads((WORK / "release.json").read_text(encoding="utf-8")), pack)
    print(f"Resource cache initialized: {cache.root}")
    print(f"Prepared released engine {pack.engine}, PCK v{pack.version}, {len(pack.entries)} entries")
    print('Local evidence:', WORK / 'release.json', WORK / 'api.json', WORK / 'pck-index.json')


def verify_references():
    evidence = json.loads((WORK / "release.json").read_text(encoding="utf-8"))
    if (ROOT / 'game-compatibility.json').exists():
        from game_environment import active, release_policy
        slot, environment = active(ROOT)
        if evidence.get('environmentFingerprint') != environment['fingerprint'] or Path(evidence['pck']).resolve() != slot / environment['pck']:
            raise ValueError('Prepared references do not match .game/current; run prepare before building')
        policy = release_policy(ROOT, environment)
        if {k: v['sha256'] for k, v in evidence['assemblies'].items()} != policy['assemblies']:
            raise ValueError('Prepared DLL identities differ from the supported release; run prepare')
        evidence['validatePackageArchive'] = policy.get('validatePackageArchive', False)
    for name, item in evidence["assemblies"].items():
        if sha(WORK / "references" / name) != item["sha256"]:
            raise ValueError(f"Changed reference: {name}; run prepare again")
    return evidence


def manifest(release=False):
    m = json.loads((source_root() / "mod.json").read_text(encoding="utf-8"))
    validate_metadata(m, release=release)
    if m["runtimeAssembly"] != "Runtime/ModAssembly.dll" or m["runtimeAssemblyPolicy"] != "required":
        raise ValueError("This builder requires Runtime/ModAssembly.dll and required policy")
    if not m["id"] or not m["runtimeEntryType"]:
        raise ValueError("Missing mod ID or entry type")
    api = json.loads((WORK / "api.json").read_text(encoding="utf-8"))
    if not 2 <= m["schemaVersion"] <= api["schemaVersion"] or not 1 <= m["runtimeApiVersion"] <= api["runtimeApiVersion"]:
        raise ValueError("Manifest API/schema exceeds prepared release")
    return m


def build(args):
    if (ROOT / 'game-compatibility.json').exists():
        from game_environment import lease
        with lease(ROOT): return _build(args)
    return _build(args)


def _build(args):
    global PACKAGE
    DIST.mkdir(parents=True, exist_ok=True)
    # The lease serializes writers. A crash also leaves this output marked stale.
    pending = DIST / ".build-incomplete"
    pending.touch()
    m = manifest(release=getattr(args, "release", False))
    PACKAGE = package_path(m)
    check_id_conflicts(m, args)
    tfm = game_framework()
    project, assembly = build_target()
    run("dotnet", "build", project, "-c", "Release", "--nologo")
    dll = project.parent / f"bin/Release/{tfm}/{assembly}.dll"
    probe_build()
    run("dotnet", PROBE, WORK / "references", dll, m["runtimeEntryType"])
    # Explicit allowlist: never archive project/references/bin wholesale.
    files = {"mod.json": (json.dumps(m, ensure_ascii=False, indent=2) + "\n").encode(),
             m["runtimeAssembly"]: dll.read_bytes()}
    for name in m.get("resources", []):
        relative = safe_path(name)
        source = (source_root() / relative).resolve()
        if not source.is_relative_to(source_root()) or source.suffix.lower() in (".dll", ".cs", ".gd", ".exe", ".ps1"):
            raise ValueError(f"Invalid content resource: {name}")
        if relative.casefold() in {p.casefold() for p in files}:
            raise ValueError(f"Reserved/duplicate archive path: {name}")
        files[relative] = source.read_bytes()
    temp = PACKAGE.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, data in sorted(files.items()):
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
        check_package(temp, release=getattr(args, "release", False))
        evidence = verify_references()
        review(temp, getattr(args, "strict", False), entry=m["runtimeAssembly"], release=evidence)
        temp.replace(PACKAGE)
    finally:
        temp.unlink(missing_ok=True)
    (DIST / "verification.json").unlink(missing_ok=True)
    for screenshot in DIST.glob("*.png"):
        screenshot.unlink()
    write_json(DIST / "build-info.json", {"packageFile": PACKAGE.name, "packageSha256": sha(PACKAGE),
               "release": evidence, "entries": sorted(files),
               "project": project.relative_to(ROOT).as_posix(), "assemblyName": assembly})
    pending.unlink()
    print(f"Built: {PACKAGE}")


def require_current_build(path, *, companion=False):
    """Gate project outputs only. Independent review can inspect historical files."""
    info = path.parent / "build-info.json"
    record = json.loads(info.read_text(encoding="utf-8")) if info.exists() else None
    # A custom test may supply unrelated packages in the same dist directory.
    if companion and (not record or record.get("packageFile") != path.name):
        return
    if (path.parent / ".build-incomplete").exists():
        raise ValueError("Latest build failed or is incomplete. Rebuild successfully before using this output.")
    if record is not None and record.get("packageSha256") != sha(path):
        raise ValueError("Package differs from the last successful build. Rebuild before using this output.")


def check_package(path, release=False):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for name in names:
            safe_path(name)
        if len({n.casefold() for n in names}) != len(names) or z.testzip():
            raise ValueError("Invalid archive paths/checksums")
        m = json.loads(z.read("mod.json"))
        validate_metadata(m, release=release)
        allowed = {"mod.json", "Runtime/ModAssembly.dll", *m.get("resources", [])}
        if set(names) != allowed or not z.read(m["runtimeAssembly"]).startswith(b"MZ"):
            raise ValueError("Unexpected files or missing managed assembly")
        return m


def check_id_conflicts(metadata, args):
    directory = getattr(args, "mods_dir", None)
    if not directory:
        return
    target = Path(directory).resolve()
    if not target.is_dir():
        raise ValueError(f"Mods directory does not exist: {target}")
    for path in sorted(target.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".pmod" or path.resolve() == PACKAGE.resolve():
            continue
        try:
            with zipfile.ZipFile(path) as archive:
                other = json.loads(archive.read("mod.json"))
            other_id = other.get("id")
            if not isinstance(other_id, str) or not other_id.strip():
                raise ValueError("missing ID")
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, AttributeError) as error:
            raise ValueError(f"Cannot inspect installed Mod ID: {path.name}: {error}") from error
        if other_id.strip().casefold() == metadata["id"]:
            if getattr(args, "allow_update", False) and path.name.casefold() == PACKAGE.name.casefold():
                continue
            raise ValueError(f"Mod ID conflict: {metadata['id']} in {path.name}; "
                             "--allow-update only permits a confirmed update of the same package filename")


def review(path, strict, *, entry=None, release=None):
    from mod_review import findings
    inventory = json.loads(run("dotnet", PROBE, "--inventory", path.resolve(), capture=True))
    with zipfile.ZipFile(path) as archive:
        files = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
    issues = list(findings(files, inventory))
    native = sum(bool(item.get("Native")) for item in inventory)
    print(f"Dependency review: files={len(files)}, DLLs={len(inventory)} "
          f"(managed={len(inventory) - native}, native={native}), warnings={len(issues)}", flush=True)
    if entry and not any(item["File"] == entry and not item.get("Native") for item in inventory):
        raise ValueError(f"{entry}: expected a managed runtime assembly")
    for file, category, detail in issues:
        print(f"WARNING [{category}] {file} - {detail}", file=sys.stderr)
    if any(category == "网络通信" for _, category, _ in issues):
        print("0.35.1 和 0.36.0 宿主会检查受限联网调用。类型引用仅供排查，0.35.0 默认仅提示。", file=sys.stderr)
    if release and release.get("validatePackageArchive"):
        run("dotnet", PROBE, WORK / "references", "--validate-archive", path.resolve())
    if issues:
        message = f"{len(issues)} compatibility warning(s). See docs/wiki/mod-review.md"
        if strict:
            raise ValueError(message)
        print(message, file=sys.stderr)


def review_package(args):
    probe_build()
    review(args.package, args.strict)
    print(f"Review completed: {args.package}")


def check(args):
    require_current_build(PACKAGE)
    metadata = check_package(PACKAGE, release=getattr(args, "release", False))
    if getattr(args, "release", False):
        if metadata != manifest(release=True):
            raise ValueError("Packaged manifest differs from current mod.json; rebuild before release")
    check_id_conflicts(metadata, args)
    probe_build()
    review(PACKAGE, getattr(args, "strict", False), entry=metadata["runtimeAssembly"], release=verify_references())
    print(f"PASS: package metadata and contents checked: {PACKAGE}")
    if getattr(args, "release", False) and not getattr(args, "mods_dir", None):
        print("Local Mod ID conflicts not checked; use --mods-dir. Global uniqueness is not verified.")


def install(args):
    require_current_build(PACKAGE)
    check_package(PACKAGE)
    target = Path(args.mods_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    dest = target / PACKAGE.name
    if dest.exists() and sha(dest) != sha(PACKAGE):
        backup = dest.with_name(dest.name + "." + sha(dest)[:12] + ".bak")
        if not backup.exists():
            shutil.copyfile(dest, backup)
    shutil.copyfile(PACKAGE, dest)
    print(f"Installed: {dest}\nEnable in game Mod management, then restart.")


def verify(args):
    require_current_build(PACKAGE)
    if EXAMPLE not in ("hello-world", "feature-lab"):
        raise ValueError("This example requires its documented functional verification; built-in log markers cover Hello World/FeatureLab only.")
    check_package(PACKAGE)
    log = Path(args.log).read_text(encoding="utf-8", errors="replace")
    m = manifest()
    start = log.rfind(f"[Mod:{m['id']}] HELLO_INIT:")
    if start < 0:
        raise ValueError("Missing runtime initialization")
    log = log[start:]
    with zipfile.ZipFile(PACKAGE) as archive:
        binary_sha = hashlib.sha256(archive.read(m["runtimeAssembly"])).hexdigest()
    if f"[Mod:{m['id']}] HELLO_BINARY: {binary_sha}" not in log:
        raise ValueError("Runtime DLL does not match the current package, or log predates binary evidence")
    markers = ("HELLO_INIT", "HELLO_READY", "HELLO_UI") if EXAMPLE == "hello-world" else (
        "HELLO_INIT", "HELLO_READY", "LAB_UI", "LAB_DIALOG", "LAB_SETTINGS", "LAB_LEVEL",
        "LAB_HUD", "LAB_BATTLE", "LAB_BONUS", "LAB_KILL", "LAB_RESULT", "LAB_TEST_PASS")
    for marker in markers:
        if f"[Mod:{m['id']}] {marker}:" not in log:
            raise ValueError(f"Missing runtime evidence: {marker}; use a fresh log from this build")
    if f"package applied: {m['id']}" not in log:
        raise ValueError("Missing host package applied evidence")
    phases = log.split(f"[Mod:{m['id']}] HELLO_SHUTDOWN:", 1)
    active = phases[0]
    if f"WARNING: [Mod:{m['id']}]" in active or "ERROR:" in active:
        raise ValueError("Runtime warnings/errors before shutdown; inspect the current log")
    write_json(DIST / "verification.json", {"packageSha256": sha(PACKAGE),
               "logSha256": sha(args.log), "log": str(Path(args.log).resolve()),
               "runtimeBinarySha256": binary_sha,
               "shutdownDiagnostics": [line for line in phases[-1].splitlines()
                   if len(phases) > 1 and line.startswith(("WARNING:", "ERROR:"))],
               "example": EXAMPLE, "markers": markers,
               "result": "runtime scenario observed"})
    print(f"PASS: {EXAMPLE}; package/binary identity and {len(markers)} runtime markers observed")


def extract(args):
    evidence_path = WORK / "release.json"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8")) if evidence_path.exists() else None
    pck = args.pck or (evidence["pck"] if evidence else None)
    if not pck:
        raise ValueError("Run prepare or specify --pck")
    pack = Pack(pck)
    names = [n for n in pack.entries if n.startswith(args.prefix)] if args.prefix else args.path
    if not names:
        raise ValueError("No matching PCK resources")
    if args.output and not getattr(args, "dependencies", False):
        pack.extract(names, args.output)
        print(f"Extracted {len(names)} files with MD5 verification")
        return
    if not evidence:
        raise ValueError("Shared cache requires prepare first")
    cache = GameCache(WORK, evidence, pack)
    report = cache.fetch(names, dependencies=getattr(args, "dependencies", False))
    if args.output:
        pack.extract(report["paths"], args.output)
    print(f"Cache: {cache.files}; extracted={report['extracted']}; reused={report['reused']}")
    if report["unresolved"]:
        print("Unresolved dependencies (not source recovery): " + ", ".join(report["unresolved"]))
    if report["unparsed"]:
        print("Binary dependencies not inspected: " + ", ".join(report["unparsed"]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("prepare"); a.add_argument("--game-dir"); a.add_argument("--pck"); a.add_argument('--analyze-only', action='store_true'); a.set_defaults(func=prepare)
    a = sub.add_parser("review", help="Review a trusted local pmod without preparing a game")
    a.add_argument("package", type=Path)
    a.add_argument("--strict", action="store_true", help="Fail on template compatibility warnings")
    a.set_defaults(func=review_package)
    a = sub.add_parser("build"); a.set_defaults(func=build)
    a = sub.add_parser("check"); a.set_defaults(func=check)
    a = sub.add_parser("install"); a.add_argument("--mods-dir", required=True); a.set_defaults(func=install)
    a = sub.add_parser("verify"); a.add_argument("--log", required=True); a.set_defaults(func=verify)
    a = sub.add_parser("extract"); a.add_argument("--pck"); a.add_argument("--output"); a.add_argument("--dependencies", action="store_true")
    group = a.add_mutually_exclusive_group(required=True); group.add_argument("--path", nargs="+"); group.add_argument("--prefix")
    a.set_defaults(func=extract)
    for command in ("build", "check", "install", "verify"):
        sub.choices[command].add_argument("--example", choices=("hello-world", *EXAMPLE_DIRS), default="hello-world")
    for command in ("build", "check"):
        parser = sub.choices[command]
        parser.add_argument("--strict", action="store_true", help="Fail on template compatibility warnings")
        parser.add_argument("--release", action="store_true", help="Reject template/example metadata before distribution")
        parser.add_argument("--mods-dir", help="Read installed top-level pmod IDs for local conflicts")
        parser.add_argument("--allow-update", action="store_true", help="Permit a confirmed same-ID/same-filename update")
    args = p.parse_args()
    if getattr(args, "allow_update", False) and not getattr(args, "mods_dir", None):
        p.error("--allow-update requires --mods-dir")
    if hasattr(args, "example"):
        select_example(args.example, for_build=args.command == "build")
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
