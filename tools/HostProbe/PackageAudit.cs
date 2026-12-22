using System.IO.Compression;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text.RegularExpressions;

// Forward compatibility snapshot (844938bc38 + f8f621388d). No game dependency.
internal static class PackageAudit
{
    private const string Host = "PVZHE.ModEditor.ModSystem.";
    private static readonly Regex Node = new(
        """^\[\s*(gd_resource|sub_resource|node|ext_resource)\b[^\]]*\btype\s*=\s*"(GDScript|CSharpScript|GDExtension|HTTPRequest|HTTPClient|WebSocketPeer|WebSocketMultiplayerPeer|StreamPeerTCP|PacketPeerUDP|TCPServer|UDPServer|ENetMultiplayerPeer|WebRTCPeerConnection)\x22""",
        RegexOptions.NonBacktracking);
    private static readonly Regex Official = new("""\A"https://www\.pvzhe\.com/mods/[1-9][0-9]*"\z""");

    public static int Run(string path)
    {
        int count = 0;
        using var zip = ZipFile.OpenRead(path);
        foreach (var file in zip.Entries)
        {
            void Report(string category, string detail)
            {
                Console.Error.WriteLine($"{file.FullName} [{category}] {detail}");
                count++;
            }

            switch (Path.GetExtension(file.FullName).ToLowerInvariant())
            {
                case ".dll":
                    if (file.Length > 64L * 1024 * 1024)
                    {
                        Report("无法检查", "DLL 超过宿主的 64 MiB 上限");
                        break;
                    }
                    using (var stream = file.Open())
                    {
                        byte[] bytes = new byte[file.Length];
                        stream.ReadExactly(bytes);
                        using var buffer = new MemoryStream(bytes, writable: false);
                        using var pe = new PEReader(buffer);
                        if (pe.HasMetadata) Inspect(pe, Report);
                        else Report("无法检查", "缺少托管元数据");
                    }
                    break;
                case ".tscn":
                case ".tres":
                    using (var input = new StreamReader(file.Open()))
                    {
                        int number = 0;
                        while (input.ReadLine() is string line)
                        {
                            number++;
                            line = line.Trim();
                            var match = Node.Match(line);
                            if (match.Success) Report("资源", $"第 {number} 行 {match.Groups[2].Value}");
                            int index = line.IndexOf('=');
                            if (index < 0) continue;
                            string key = line[..index].TrimEnd(), value = line[(index + 1)..].Trim();
                            if (value is "null" or "\"\"") continue;
                            if (key == "script/source" || (key == "uri" && !Official.IsMatch(value)))
                                Report("资源", $"第 {number} 行 {key}");
                        }
                    }
                    break;
            }
        }
        if (count > 0)
            Console.Error.WriteLine("请移除受限引用或更换依赖。更新由宿主按 postId 检查。详见 docs/wiki/mod-policy.md");
        return count == 0 ? 0 : 1;
    }

    private static bool DisplayQuery(MetadataReader md, MethodDefinition method)
    {
        var import = method.GetImport();
        if (import.Module.IsNil || !md.StringComparer.Equals(md.GetModuleReference(import.Module).Name, "user32.dll", true))
            return false;
        // ECMA-335 static method signature: header, arity, return, arguments.
        var signature = md.GetBlobBytes(method.Signature);
        return md.GetString(import.Name) switch
        {
            "GetSystemMetrics" => signature is [0, 1, 8, 8],
            "GetSystemMetricsForDpi" => signature is [0, 2, 8, 8, 9],
            _ => false
        };
    }

    private static void Inspect(PEReader pe, Action<string, string> report)
    {
        var header = pe.PEHeaders.CorHeader;
        if (header == null || !header.Flags.HasFlag(CorFlags.ILOnly) || header.ManagedNativeHeaderDirectory.Size != 0)
            report("原生调用", "非纯 IL 程序集");
        var md = pe.GetMetadataReader();
        foreach (var handle in md.MethodDefinitions)
        {
            var method = md.GetMethodDefinition(handle);
            if (method.Attributes.HasFlag(MethodAttributes.PinvokeImpl) && !DisplayQuery(md, method))
                report("原生调用", "P/Invoke " + md.GetString(method.Name));
        }
        var names = new Dictionary<TypeReferenceHandle, string>();
        var gameTypes = new HashSet<TypeReferenceHandle>();
        foreach (var handle in md.TypeReferences)
        {
            var type = md.GetTypeReference(handle);
            var scope = type.ResolutionScope;
            var ns = md.GetString(type.Namespace);
            var name = (ns.Length == 0 ? "" : ns + ".") + md.GetString(type.Name);
            names.Add(handle, name);
            bool game = scope.Kind == HandleKind.AssemblyReference &&
                md.StringComparer.Equals(md.GetAssemblyReference((AssemblyReferenceHandle)scope).Name, "PlantsVsZombies", true);
            if (game) gameTypes.Add(handle);
            if (TypeRule(name, game) is string category) report(category, name);
        }
        foreach (var handle in md.MemberReferences)
        {
            var member = md.GetMemberReference(handle);
            if (member.Parent.Kind != HandleKind.TypeReference) continue;
            string type = names[(TypeReferenceHandle)member.Parent], name = md.GetString(member.Name);
            if (gameTypes.Contains((TypeReferenceHandle)member.Parent) &&
                (type, name) is ("NativeHttpRequest", "Request" or "RequestRaw")
                    or (Host + "XWModUpdateService", "ReportAvailableAsync" or "ReportUpToDateAsync"))
                Console.Error.WriteLine($"[运行时拒绝，需迁移] {type}.{name}");
            if (MemberRule(type, name) is string category) report(category, type + "." + name);
        }
    }

    private static string? TypeRule(string type, bool game)
    {
        if (game) return type switch
        {
            "InternetServerManager" or "OnlineLevelStatisticsReporter" => "网络",
            "DialogBoxNewVersion" or Host + "AndroidModInstallIntent" or Host + "XWModPackageInstaller" => "安装更新",
            _ => null
        };
        if (type.StartsWith("System.Net.", StringComparison.Ordinal))
            return type is "System.Net.WebUtility" or "System.Net.Http.HttpMethod" or "System.Net.HttpStatusCode"
                or "System.Net.IPAddress" or "System.Net.IPEndPoint" or "System.Net.Sockets.AddressFamily" ? null : "网络";
        if (type.StartsWith("Godot.ENet", StringComparison.Ordinal) || type.StartsWith("Godot.WebSocket", StringComparison.Ordinal)
            || type.StartsWith("Godot.WebRtc", StringComparison.Ordinal)) return "网络";
        if (type.StartsWith("System.Reflection.Emit.", StringComparison.Ordinal)) return "动态加载";
        return type switch
        {
            "Godot.HttpClient" or "Godot.HttpRequest" or "Godot.UpnpDevice" or "Godot.Upnp" or "Godot.IPInstance"
                or "Godot.IP" or "Godot.DtlsServer" or "Godot.PacketPeerDtls" or "Godot.StreamPeerTls"
                or "Godot.UdpServer" or "Godot.TcpServer" or "Godot.StreamPeerTcp" or "Godot.PacketPeerUdp"
                or "Microsoft.VisualBasic.Devices.Network" => "网络",
            "Godot.CSharpScript" or "Godot.GDScript" or "Godot.JavaScriptBridgeInstance" or "Godot.JavaScriptBridge" => "动态脚本",
            "Godot.JavaClassWrapperInstance" or "Godot.JavaClassWrapper" or "Godot.GDExtensionManagerInstance"
                or "Godot.GDExtensionManager" or "Godot.GDExtension" or "System.Runtime.InteropServices.NativeLibrary" => "原生调用",
            "System.Runtime.Loader.AssemblyLoadContext" or "System.Runtime.CompilerServices.UnsafeAccessorAttribute" => "动态加载",
            _ => null
        };
    }

    private static string? MemberRule(string type, string name) => (type, name) switch
    {
        ("Global", "set_newVersion" or "set_hasNewVersion" or "set_uri") => "安装更新",
        ("MultiPlayerManager", "JoinMatch" or "CreateMatch") => "网络",
        ("Godot.Script", "Reload" or "set_SourceCode") => "动态脚本",
        ("Godot.OSInstance" or "Godot.OS", "Execute" or "ExecuteWithPipe" or "ShellOpen" or "ShellShowInFileManager"
            or "SetRestartOnExit" or "CreateInstance" or "CreateProcess") => "外部程序",
        ("Godot.LinkButton", "set_Uri") or ("System.Diagnostics.Process", "Start")
            or ("Microsoft.VisualBasic.Interaction", "Shell") => "外部程序",
        ("Godot.ClassDBInstance" or "Godot.ClassDB", "ClassCallStatic" or "Instantiate")
            or ("Godot.ProjectSettingsInstance" or "Godot.ProjectSettings", "LoadResourcePack")
            or (Host + "ModLoader", "ApplyMod" or "LoadMod" or "LoadAllDetailed" or "LoadAll")
            or ("System.Activator", "CreateInstanceFrom") => "动态加载",
        ("System.AppDomain" or "System.Reflection.Assembly", _) when name.StartsWith("Load", StringComparison.Ordinal)
            || name.StartsWith("CreateInstance", StringComparison.Ordinal) => "动态加载",
        ("System.Runtime.InteropServices.Marshal", _) when name.StartsWith("GetDelegateForFunctionPointer", StringComparison.Ordinal) => "原生调用",
        _ => null
    };
}
