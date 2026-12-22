"""Template design review heuristics. Findings are not predictions of a loader verdict."""
from pathlib import PurePosixPath
import zipfile


# Match .NET metadata names, never text in comments, URLs or display strings.
GROUPS = {
    "网络通信": ("System.Net.Http.HttpClient", "System.Net.WebClient", "System.Net.Sockets.Socket",
             "System.Net.Sockets.TcpClient", "System.Net.Sockets.UdpClient", "System.Net.WebSockets.ClientWebSocket",
             "Godot.HttpRequest", "Godot.HttpClient"),
    "安装更新": ("Velopack.UpdateManager", "Squirrel.UpdateManager"),
    "动态脚本": ("Microsoft.CodeAnalysis.CSharp.CSharpCompilation", "Microsoft.CodeAnalysis.CSharp.Scripting.CSharpScript",
             "System.Reflection.Emit.DynamicMethod", "Godot.GDScript"),
    "外部程序": ("System.Diagnostics.Process::Start", "Godot.OS::Execute", "Godot.OS::ShellOpen"),
    "原生调用": ("System.Runtime.InteropServices.NativeLibrary::Load",),
    "动态加载": ("System.Reflection.Assembly::Load", "System.Reflection.Assembly::LoadFrom",
             "System.Reflection.Assembly::LoadFile", "System.Runtime.Loader.AssemblyLoadContext::LoadFromAssemblyPath"),
}

PAYLOADS = {".msi": "安装更新", ".apk": "安装更新", ".exe": "外部程序", ".bat": "外部程序",
            ".ps1": "外部程序", ".gd": "动态脚本", ".so": "原生调用", ".dylib": "原生调用"}


def findings(path, inventory):
    for item in inventory:
        symbols = set(item["Symbols"])
        for category, indicators in GROUPS.items():
            for symbol in indicators:
                if symbol in symbols:
                    yield item["File"], category, symbol
        for native in item["Imports"]:
            yield item["File"], "原生调用", native

    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            category = PAYLOADS.get(PurePosixPath(entry.filename).suffix.lower())
            if category and not entry.is_dir():
                yield entry.filename, category, "请确认是否需要随包分发"
