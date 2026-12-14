using System;
using System.Runtime.InteropServices;

namespace OniBridge
{
    internal static class BridgeArguments
    {
        [DllImport("kernel32.dll", ExactSpelling = true)]
        private static extern IntPtr GetCommandLineW();

        [DllImport("shell32.dll", ExactSpelling = true)]
        private static extern IntPtr CommandLineToArgvW(IntPtr command, out int count);

        [DllImport("kernel32.dll", ExactSpelling = true)]
        private static extern IntPtr LocalFree(IntPtr memory);

        // Some embedded Mono hosts invoke managed callbacks without initializing
        // Main. Read only this process's argv and retain the executable at index 0.
        internal static string[] Read()
        {
            string[] managed = Environment.GetCommandLineArgs();
            if (managed.Length != 0 || Environment.OSVersion.Platform != PlatformID.Win32NT)
                return managed;
            IntPtr command = GetCommandLineW();
            if (command == IntPtr.Zero) throw new InvalidOperationException("no_command_line");
            int count;
            IntPtr argv = CommandLineToArgvW(command, out count);
            if (argv == IntPtr.Zero) throw new InvalidOperationException("invalid_command_line");
            try
            {
                var parsed = new string[count];
                for (int i = 0; i < count; ++i)
                    parsed[i] = Marshal.PtrToStringUni(Marshal.ReadIntPtr(argv, i * IntPtr.Size));
                return parsed;
            }
            finally { LocalFree(argv); }
        }
    }
}
