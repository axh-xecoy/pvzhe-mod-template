"""Template design review heuristics. Findings are not predictions of a loader verdict."""
from pathlib import PurePosixPath


# Match .NET metadata names, never text in comments, URLs or display strings.
GROUPS = {
    "网络通信": ("System.Net.Http.HttpClient", "System.Net.WebClient", "System.Net.WebRequest",
             "System.Net.HttpWebRequest", "System.Net.HttpListener", "System.Net.Sockets.Socket",
             "System.Net.Sockets.TcpClient", "System.Net.Sockets.TcpListener", "System.Net.Sockets.UdpClient",
             "System.Net.WebSockets.ClientWebSocket", "Godot.HttpRequest", "Godot.HttpClient",
             "Godot.WebSocketPeer", "Godot.WebSocketMultiplayerPeer", "Godot.StreamPeerTcp",
             "Godot.PacketPeerUdp", "Godot.TcpServer", "Godot.UdpServer", "Godot.ENetConnection",
             "Godot.ENetMultiplayerPeer", "Godot.WebRtcPeerConnection", "Godot.WebRtcMultiplayerPeer"),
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


def findings(files, inventory):
    if not inventory:
        yield "(package)", "检查范围", "未发现 DLL，未检查托管依赖。资源包请另验资源与清单。"
    for item in inventory:
        if item.get("Native"):
            yield item["File"], "原生调用", "原生 Windows DLL，未分析其内部依赖"
            continue
        symbols = set(item["Symbols"])
        for category, indicators in GROUPS.items():
            for symbol in indicators:
                if symbol in symbols:
                    yield item["File"], category, symbol
        for native in item["Imports"]:
            yield item["File"], "原生调用", native

    for filename in files:
        category = PAYLOADS.get(PurePosixPath(filename).suffix.lower())
        if category:
            yield filename, category, "请确认是否需要随包分发"
