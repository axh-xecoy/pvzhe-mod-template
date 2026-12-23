using System.IO.Compression;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;

// Collect evidence only. Never resolve or execute the package's assemblies.
internal record DependencyInventory(string File, SortedSet<string> Symbols, SortedSet<string> Imports)
{
    public bool Native { get; private set; }

    public static IEnumerable<DependencyInventory> Read(string package)
    {
        using var archive = ZipFile.OpenRead(package);
        foreach (var entry in archive.Entries.Where(e => e.Name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)))
        {
            var item = new DependencyInventory(entry.FullName, new(StringComparer.Ordinal), new(StringComparer.Ordinal));
            try
            {
                // Bound memory for local developer tooling, including compressed entries.
                if (entry.Length > 128 * 1024 * 1024)
                    throw new InvalidDataException("DLL exceeds the template's 128 MiB inspection budget");
                using var input = entry.Open();
                var data = new byte[entry.Length];
                input.ReadExactly(data);
                using var stream = new MemoryStream(data, writable: false);
                using var image = new PEReader(stream);
                if (image.HasMetadata)
                    item.Index(image.GetMetadataReader());
                else if (image.PEHeaders.PEHeader != null && image.PEHeaders.IsDll &&
                         image.PEHeaders.CorHeader == null)
                    item.Native = true;
                else
                    throw new InvalidDataException("expected a managed assembly or native PE DLL");
            }
            catch (Exception error) when (error is BadImageFormatException or InvalidOperationException
                                          or IOException or InvalidDataException or ArgumentException)
            {
                throw new InvalidDataException($"{entry.FullName}: cannot inspect DLL: {error.Message}", error);
            }
            yield return item;
        }
    }

    private void Index(MetadataReader metadata)
    {
        string Qualified(TypeReferenceHandle handle)
        {
            var reference = metadata.GetTypeReference(handle);
            return $"{metadata.GetString(reference.Namespace)}.{metadata.GetString(reference.Name)}";
        }

        foreach (var type in metadata.TypeReferences)
            Symbols.Add(Qualified(type));

        foreach (var reference in metadata.MemberReferences)
        {
            var member = metadata.GetMemberReference(reference);
            if (member.Parent.Kind == HandleKind.TypeReference)
                Symbols.Add(Qualified((TypeReferenceHandle)member.Parent) + "::" + metadata.GetString(member.Name));
        }

        foreach (var method in metadata.MethodDefinitions)
        {
            var native = metadata.GetMethodDefinition(method).GetImport();
            if (!native.Module.IsNil)
                Imports.Add(metadata.GetString(metadata.GetModuleReference(native.Module).Name) + "!" +
                            metadata.GetString(native.Name));
        }
    }
}
