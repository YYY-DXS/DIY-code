// LumenDesktopHost - production WebView2 host for the Lumen desktop-card layer.
//
// A raw Win32 window is created as a WS_CHILD of explorer's Progman (the raw
// technique proven by native\SpikeWebView2): no top-level window, no taskbar
// button, no Alt+Tab entry, WS_EX_NOACTIVATE, full primary work area, z-ordered
// to the top of Progman's children. A CoreWebView2Controller is attached
// directly to that HWND. The window starts with an EMPTY window region so the
// desktop stays fully usable until the page reports the card rectangles; the
// page then drives the window shape with a tiny postMessage protocol:
//
//   {"type":"region","mode":"cards","rects":[{"x":0,"y":0,"w":143,"h":110,"r":14}, ...]}
//   {"type":"region","mode":"full"}
//
// "cards"  -> union of rounded rects (CreateRoundRectRgn + CombineRgn RGN_OR)
//             -> SetWindowRgn(host, union, true)
// "full"   -> SetWindowRgn(host, IntPtr.Zero, true) so a drag can cross the
//             gaps between cards without losing mouse capture.
//
// Rect coordinates are CSS pixels relative to the page viewport; the host
// multiplies them by CoreWebView2Controller.RasterizationScale (1.0 at 100%
// DPI) and clamps them to the window client area.
//
// BUILD : native\LumenDesktopHost\build.ps1  (csc from .NET Framework 4.x)
// RUN   : the DEPLOYED copy in C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe
//         (workspace-built exes carry a Low integrity label from the DSH
//          sandbox; a Low-IL process cannot parent a window under Progman,
//          see RESULT.md section "Low-IL gotcha")
//
// Command line:
//   LumenDesktopHost.exe [--url <url>] [--log <path>] [--user-data-dir <dir>]
//                        [--retry <n>] [--retry-delay <ms>] [--transparent]
//                        [--devtools] [--help]
//
// Exit codes: 0 clean shutdown, 1 bad arguments, 2 initial navigation failed,
//             3 host window creation failed, 4 WebView2 init failed,
//             5 WebView2 browser process exited.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;

namespace LumenDesktopHost
{
    // ---------------------------------------------------------------------
    // Logging: every line is appended to a file next to the exe. There is no
    // console (the exe is /target:winexe), so the log file is the only
    // diagnostic channel - the verifier and supervisors tail it.
    // ---------------------------------------------------------------------
    internal static class Log
    {
        private static readonly object SyncRoot = new object();
        private static string _path = "lumen-desktop-host.log";
        private static bool _fileOk = true;

        public static string FilePath
        {
            get { return _path; }
        }

        public static void Init(string path)
        {
            _path = path;
            lock (SyncRoot)
            {
                try
                {
                    string dir = Path.GetDirectoryName(path);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    File.WriteAllText(path, "", new UTF8Encoding(false));
                    _fileOk = true;
                }
                catch (Exception ex)
                {
                    _fileOk = false;
                    Debug.WriteLine("LumenDesktopHost: cannot open log " + path + ": " + ex.Message);
                }
            }
            Write("INFO:", "log file " + path);
        }

        public static void Write(string level, string message)
        {
            string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture)
                          + " " + level + " " + message;
            lock (SyncRoot)
            {
                if (_fileOk)
                {
                    try
                    {
                        File.AppendAllText(_path, line + "\r\n", new UTF8Encoding(false));
                    }
                    catch
                    {
                        _fileOk = false;
                    }
                }
                Debug.WriteLine("LumenDesktopHost: " + line);
            }
        }

        public static void Info(string message) { Write("INFO:", message); }
        public static void Stage(string message) { Write("STAGE:", message); }
        public static void Warn(string message) { Write("WARN:", message); }
        public static void Error(string message) { Write("ERROR:", message); }
        public static void Region(string message) { Write("REGION", message); }
    }

    // ---------------------------------------------------------------------
    // Win32 imports and constants used by the host.
    // ---------------------------------------------------------------------
    internal static class Native
    {
        public const int GWL_STYLE = -16;
        public const int GWL_EXSTYLE = -20;

        public const long WS_CHILD = 0x40000000L;
        public const long WS_VISIBLE = 0x10000000L;
        public const long WS_CLIPSIBLINGS = 0x04000000L;
        public const long WS_CLIPCHILDREN = 0x02000000L;

        public const long WS_EX_TOOLWINDOW = 0x00000080L;
        public const long WS_EX_NOACTIVATE = 0x08000000L;

        public const int SWP_NOSIZE = 0x0001;
        public const int SWP_NOMOVE = 0x0002;
        public const int SWP_NOZORDER = 0x0004;
        public const int SWP_NOACTIVATE = 0x0010;
        public const int SWP_FRAMECHANGED = 0x0020;
        public const int SWP_SHOWWINDOW = 0x0040;

        public const int SW_SHOWNOACTIVATE = 4;

        public const int RDW_INVALIDATE = 0x0001;
        public const int RDW_ERASE = 0x0004;
        public const int RDW_ALLCHILDREN = 0x0080;

        public const uint PM_REMOVE = 0x0001;
        public const uint WM_QUIT = 0x0012;

        public const int RGN_OR = 2;
        public const int ERROR = 0;

        public const uint WM_CLOSE = 0x0010;
        public const uint WM_DESTROY = 0x0002;
        public const uint WM_ERASEBKGND = 0x0014;
        public const uint WM_SIZE = 0x0005;
        public const uint WM_DPICHANGED = 0x02E0;
        public const uint WM_DISPLAYCHANGE = 0x007E;
        public const uint WM_SETTINGCHANGE = 0x001A;
        public const uint SPI_SETWORKAREA = 0x002F;

        // first WM_APP message is ours, used by UiSyncContext
        public const uint WM_APP = 0x8000;
        public const uint WM_SYNC_TICK = WM_APP + 1;

        public const uint SPI_GETWORKAREA = 0x0030;

        public const int SM_CXSCREEN = 0;
        public const int SM_CYSCREEN = 1;

        public static readonly IntPtr HWND_TOP = IntPtr.Zero;
        public static readonly IntPtr HWND_MESSAGE = new IntPtr(-3);

        public static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = new IntPtr(-4);
        public static readonly IntPtr DPI_AWARENESS_CONTEXT_SYSTEM_AWARE = new IntPtr(-2);

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;

            public int Width { get { return Right - Left; } }
            public int Height { get { return Bottom - Top; } }

            public override string ToString()
            {
                return "(" + Left + "," + Top + "," + Right + "," + Bottom + ")";
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct POINT
        {
            public int X;
            public int Y;

            public override string ToString()
            {
                return "(" + X + "," + Y + ")";
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct MSG
        {
            public IntPtr hwnd;
            public uint message;
            public IntPtr wParam;
            public IntPtr lParam;
            public uint time;
            public POINT pt;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct WNDCLASS
        {
            public uint style;
            public IntPtr lpfnWndProc;
            public int cbClsExtra;
            public int cbWndExtra;
            public IntPtr hInstance;
            public IntPtr hIcon;
            public IntPtr hCursor;
            public IntPtr hbrBackground;
            [MarshalAs(UnmanagedType.LPWStr)] public string lpszMenuName;
            [MarshalAs(UnmanagedType.LPWStr)] public string lpszClassName;
        }

        public delegate IntPtr WndProcDelegate(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr FindWindowExW(IntPtr hWndParent, IntPtr hWndChildAfter, string lpClassName, string lpWindowName);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern ushort RegisterClassW(ref WNDCLASS lpWndClass);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr CreateWindowExW(int dwExStyle, string lpClassName, string lpWindowName,
            int dwStyle, int x, int y, int nWidth, int nHeight, IntPtr hWndParent, IntPtr hMenu,
            IntPtr hInstance, IntPtr lpParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr DefWindowProcW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr GetModuleHandleW(string lpModuleName);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr LoadCursorW(IntPtr hInstance, IntPtr lpCursorName);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int x, int y, int cx, int cy, int uFlags);

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool DestroyWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern IntPtr GetParent(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

        [DllImport("user32.dll")]
        public static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

        [DllImport("user32.dll")]
        public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetClassNameW(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW", SetLastError = true)]
        public static extern IntPtr GetWindowLongPtrW(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetWindowRgn(IntPtr hWnd, IntPtr hRgn, bool bRedraw);

        [DllImport("user32.dll")]
        public static extern bool RedrawWindow(IntPtr hWnd, IntPtr lprcUpdate, IntPtr hrgnUpdate, int flags);

        [DllImport("user32.dll")]
        public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

        [DllImport("user32.dll")]
        public static extern bool SystemParametersInfoW(uint uiAction, uint uiParam, out RECT pvParam, uint fWinIni);

        [DllImport("user32.dll")]
        public static extern int GetSystemMetrics(int nIndex);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam,
            uint fuFlags, uint uTimeout, out IntPtr lpdwResult);

        [DllImport("user32.dll")]
        public static extern int GetMessageW(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax);

        [DllImport("user32.dll")]
        public static extern bool PeekMessageW(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin,
            uint wMsgFilterMax, uint wRemoveMsg);

        [DllImport("user32.dll")]
        public static extern bool TranslateMessage(ref MSG lpMsg);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr DispatchMessageW(ref MSG lpMsg);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern void PostQuitMessage(int nExitCode);

        // GDI region helpers
        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr CreateRectRgn(int x1, int y1, int x2, int y2);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern IntPtr CreateRoundRectRgn(int x1, int y1, int x2, int y2, int w, int h);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern int CombineRgn(IntPtr hrgnDst, IntPtr hrgnSrc1, IntPtr hrgnSrc2, int fnCombineMode);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern bool DeleteObject(IntPtr hObject);

        [DllImport("gdi32.dll")]
        public static extern IntPtr CreateSolidBrush(int color);

        // DPI awareness
        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern IntPtr GetThreadDpiAwarenessContext();

        [DllImport("user32.dll")]
        public static extern IntPtr GetWindowDpiAwarenessContext(IntPtr hwnd);

        [DllImport("user32.dll")]
        public static extern bool AreDpiAwarenessContextsEqual(IntPtr a, IntPtr b);

        public static string Hex(IntPtr p)
        {
            return "0x" + p.ToInt64().ToString("X");
        }

        public static string ClassOf(IntPtr hWnd)
        {
            StringBuilder sb = new StringBuilder(256);
            try { GetClassNameW(hWnd, sb, sb.Capacity); }
            catch { }
            return sb.ToString();
        }

        public static string TextOf(IntPtr hWnd)
        {
            StringBuilder sb = new StringBuilder(512);
            try { GetWindowTextW(hWnd, sb, sb.Capacity); }
            catch { }
            return sb.ToString();
        }

        public static string DpiContextName(IntPtr ctx)
        {
            if (ctx == DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) return "PER_MONITOR_AWARE_V2";
            if (ctx == DPI_AWARENESS_CONTEXT_SYSTEM_AWARE) return "SYSTEM_AWARE";
            if (ctx == new IntPtr(-1)) return "UNAWARE";
            if (ctx == new IntPtr(-3)) return "PER_MONITOR_AWARE";
            return "other(" + ctx.ToInt64() + ")";
        }
    }

    // ---------------------------------------------------------------------
    // Process integrity self-diagnostic. A workspace-built exe carries the
    // sandbox's inherited "Low Mandatory Level" label and runs at Low IL,
    // where UIPI refuses Low -> Medium cross-process window parenting
    // (CreateWindowExW into Progman fails with ERROR_ACCESS_DENIED=5). The
    // deployed copy in C:\Users\Public must report Medium here.
    // ---------------------------------------------------------------------
    internal static class Integrity
    {
        private const uint TOKEN_QUERY = 0x0008;
        private const int TokenIntegrityLevel = 25;

        [StructLayout(LayoutKind.Sequential)]
        private struct SID_AND_ATTRIBUTES
        {
            public IntPtr Sid;
            public int Attributes;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct TOKEN_MANDATORY_LABEL
        {
            public SID_AND_ATTRIBUTES Label;
        }

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern bool GetTokenInformation(IntPtr tokenHandle, int tokenInformationClass,
            IntPtr tokenInformation, int tokenInformationLength, out int returnLength);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetCurrentProcess();

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern IntPtr GetSidSubAuthorityCount(IntPtr pSid);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern IntPtr GetSidSubAuthority(IntPtr pSid, int nSubAuthority);

        public static string LevelName()
        {
            IntPtr token = IntPtr.Zero;
            IntPtr buffer = IntPtr.Zero;
            try
            {
                if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, out token))
                    return "unknown(OpenProcessToken err=" + Marshal.GetLastWin32Error() + ")";
                int size;
                GetTokenInformation(token, TokenIntegrityLevel, IntPtr.Zero, 0, out size);
                if (size <= 0) return "unknown(size)";
                buffer = Marshal.AllocHGlobal(size);
                if (!GetTokenInformation(token, TokenIntegrityLevel, buffer, size, out size))
                    return "unknown(GetTokenInformation err=" + Marshal.GetLastWin32Error() + ")";
                TOKEN_MANDATORY_LABEL label =
                    (TOKEN_MANDATORY_LABEL)Marshal.PtrToStructure(buffer, typeof(TOKEN_MANDATORY_LABEL));
                if (label.Label.Sid == IntPtr.Zero) return "unknown(no sid)";
                IntPtr countPtr = GetSidSubAuthorityCount(label.Label.Sid);
                if (countPtr == IntPtr.Zero) return "unknown(no count)";
                int count = Marshal.ReadByte(countPtr);
                if (count < 1) return "unknown(count=0)";
                IntPtr ridPtr = GetSidSubAuthority(label.Label.Sid, count - 1);
                if (ridPtr == IntPtr.Zero) return "unknown(no rid)";
                int rid = Marshal.ReadInt32(ridPtr);
                string name;
                switch (rid)
                {
                    case 0x0000: name = "Untrusted"; break;
                    case 0x1000: name = "Low"; break;
                    case 0x2000: name = "Medium"; break;
                    case 0x3000: name = "High"; break;
                    case 0x4000: name = "System"; break;
                    case 0x5000: name = "Protected"; break;
                    default: name = "Unknown"; break;
                }
                return name + "(0x" + rid.ToString("X") + ")";
            }
            catch (Exception ex)
            {
                return "unknown(" + ex.Message + ")";
            }
            finally
            {
                if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
                if (token != IntPtr.Zero) CloseHandle(token);
            }
        }
    }

    // ---------------------------------------------------------------------
    // Job-object guard: the WebView2 runtime keeps its browser/helper process
    // tree alive for tens of seconds after the last controller is closed (the
    // host process itself exits immediately). Assigning this process to a
    // "kill on job close" job makes every child - including the WebView2
    // browser process and its renderers - die with the host, so a crashed or
    // force-killed host can never leave orphaned msedgewebview2.exe processes
    // behind on the desktop machine.
    // ---------------------------------------------------------------------
    internal static class JobGuard
    {
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr hJob, int jobObjectInfoClass,
            IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetCurrentProcess();

        // Intentionally never closed: closing the last handle would terminate
        // this process from inside the job. The OS closes it on process exit,
        // which is exactly when the kill-on-close action should run.
        private static IntPtr _job = IntPtr.Zero;

        public static bool Install(out string detail)
        {
            detail = "not installed";
            IntPtr job = CreateJobObjectW(IntPtr.Zero, null);
            if (job == IntPtr.Zero)
            {
                detail = "CreateJobObject failed err=" + Marshal.GetLastWin32Error();
                return false;
            }
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            int size = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try
            {
                Marshal.StructureToPtr(info, buffer, false);
                if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, buffer, (uint)size))
                {
                    detail = "SetInformationJobObject failed err=" + Marshal.GetLastWin32Error();
                    return false;
                }
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
            if (!AssignProcessToJobObject(job, GetCurrentProcess()))
            {
                detail = "AssignProcessToJobObject failed err=" + Marshal.GetLastWin32Error();
                return false;
            }
            _job = job;
            detail = "kill-on-close job active";
            return true;
        }
    }

    // ---------------------------------------------------------------------
    // Shutdown reaper. The WebView2 runtime's browser process is managed by
    // Edge's own job object and can outlive the host by tens of seconds even
    // after CoreWebView2Controller.Close() (the job guard above does not
    // always reach it). On shutdown we therefore terminate our own
    // msedgewebview2.exe descendants explicitly, after the clean Close() has
    // been attempted and the message queue has been pumped.
    // ---------------------------------------------------------------------
    internal static class ProcessReaper
    {
        private const uint TH32CS_SNAPPROCESS = 0x00000002;
        private const uint PROCESS_TERMINATE = 0x0001;
        private const int MAX_SNAPSHOT_ROWS = 4096;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct PROCESSENTRY32W
        {
            public uint dwSize;
            public uint cntUsage;
            public uint th32ProcessID;
            public IntPtr th32DefaultHeapID;
            public uint th32ModuleID;
            public uint cntThreads;
            public uint th32ParentProcessID;
            public int pcPriClassBase;
            public uint dwFlags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string szExeFile;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr CreateToolhelp32Snapshot(uint dwFlags, uint th32ProcessID);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool Process32FirstW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool Process32NextW(IntPtr hSnapshot, ref PROCESSENTRY32W lppe);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateProcess(IntPtr hProcess, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll")]
        private static extern uint GetCurrentProcessId();

        private struct ProcRow
        {
            public uint Pid;
            public uint ParentPid;
            public string Name;
        }

        private static List<ProcRow> Snapshot()
        {
            List<ProcRow> rows = new List<ProcRow>();
            IntPtr snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            if (snapshot == IntPtr.Zero || snapshot == new IntPtr(-1)) return rows;
            try
            {
                PROCESSENTRY32W entry = new PROCESSENTRY32W();
                entry.dwSize = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
                bool ok = Process32FirstW(snapshot, ref entry);
                while (ok && rows.Count < MAX_SNAPSHOT_ROWS)
                {
                    ProcRow row = new ProcRow();
                    row.Pid = entry.th32ProcessID;
                    row.ParentPid = entry.th32ParentProcessID;
                    row.Name = entry.szExeFile;
                    rows.Add(row);
                    ok = Process32NextW(snapshot, ref entry);
                }
            }
            finally
            {
                CloseHandle(snapshot);
            }
            return rows;
        }

        /// <summary>
        /// Terminate every descendant of this process whose exe name matches
        /// <paramref name="exeNamePrefix"/> (case-insensitive). Returns count.
        /// </summary>
        public static int TerminateDescendants(string exeNamePrefix)
        {
            try
            {
                List<ProcRow> rows = Snapshot();
                if (rows.Count == 0) return 0;
                Dictionary<uint, List<uint>> children = new Dictionary<uint, List<uint>>();
                for (int i = 0; i < rows.Count; i++)
                {
                    uint parent = rows[i].ParentPid;
                    List<uint> list;
                    if (!children.TryGetValue(parent, out list))
                    {
                        list = new List<uint>();
                        children[parent] = list;
                    }
                    list.Add(rows[i].Pid);
                }
                Dictionary<uint, string> names = new Dictionary<uint, string>();
                for (int i = 0; i < rows.Count; i++) names[rows[i].Pid] = rows[i].Name;

                List<uint> queue = new List<uint>();
                queue.Add(GetCurrentProcessId());
                HashSet<uint> seen = new HashSet<uint>();
                int terminated = 0;
                for (int index = 0; index < queue.Count; index++)
                {
                    uint current = queue[index];
                    List<uint> kids;
                    if (!children.TryGetValue(current, out kids)) continue;
                    for (int k = 0; k < kids.Count; k++)
                    {
                        uint child = kids[k];
                        if (!seen.Add(child)) continue;
                        queue.Add(child);
                        string name;
                        if (!names.TryGetValue(child, out name) || name == null) continue;
                        if (name.IndexOf(exeNamePrefix, StringComparison.OrdinalIgnoreCase) < 0) continue;
                        IntPtr handle = OpenProcess(PROCESS_TERMINATE, false, child);
                        if (handle == IntPtr.Zero)
                        {
                            Log.Warn("reaper: OpenProcess pid=" + child + " name=" + name +
                                     " err=" + Marshal.GetLastWin32Error());
                            continue;
                        }
                        try
                        {
                            if (TerminateProcess(handle, 1))
                            {
                                terminated++;
                            }
                            else
                            {
                                Log.Warn("reaper: TerminateProcess pid=" + child + " name=" + name +
                                         " err=" + Marshal.GetLastWin32Error());
                            }
                        }
                        finally
                        {
                            CloseHandle(handle);
                        }
                    }
                }
                Log.Info("reaper: terminated=" + terminated + " descendants=" + queue.Count);
                return terminated;
            }
            catch (Exception ex)
            {
                Log.Warn("process reaper failed: " + ex.Message);
                return 0;
            }
        }
    }

    // ---------------------------------------------------------------------
    // Minimal, dependency-free JSON parser (net462 csc build has no
    // System.Text.Json). Only used for the small region protocol messages,
    // with size/depth limits and precise error messages.
    // ---------------------------------------------------------------------
    internal static class Json
    {
        private const int MaxDepth = 32;
        private const int MaxLength = 1024 * 1024;

        public static object Parse(string text)
        {
            if (text == null) throw new FormatException("JSON is null");
            if (text.Length > MaxLength) throw new FormatException("JSON too large (" + text.Length + " chars)");
            Parser p = new Parser(text);
            object value = p.ParseValue(0);
            p.SkipWhitespace();
            if (!p.End) throw p.Error("unexpected trailing characters");
            return value;
        }

        public static string GetString(Dictionary<string, object> obj, string key)
        {
            object value;
            if (obj != null && obj.TryGetValue(key, out value))
            {
                string s = value as string;
                if (s != null) return s;
            }
            return null;
        }

        public static List<object> GetArray(Dictionary<string, object> obj, string key)
        {
            object value;
            if (obj != null && obj.TryGetValue(key, out value)) return value as List<object>;
            return null;
        }

        public static bool TryGetNumber(Dictionary<string, object> obj, string key, out double number)
        {
            number = 0;
            object value;
            if (obj == null || !obj.TryGetValue(key, out value)) return false;
            if (value is double) { number = (double)value; return true; }
            if (value is long) { number = (long)value; return true; }
            return false;
        }

        public static string DescribeType(object value)
        {
            if (value == null) return "null";
            if (value is string) return "string";
            if (value is double || value is long) return "number";
            if (value is bool) return "boolean";
            if (value is List<object>) return "array";
            if (value is Dictionary<string, object>) return "object";
            return value.GetType().Name;
        }

        private sealed class Parser
        {
            private readonly string _s;
            private int _i;

            public Parser(string s)
            {
                _s = s;
                _i = 0;
            }

            public bool End { get { return _i >= _s.Length; } }

            public FormatException Error(string message)
            {
                return new FormatException(message + " at offset " + _i);
            }

            public void SkipWhitespace()
            {
                while (_i < _s.Length)
                {
                    char c = _s[_i];
                    if (c == ' ' || c == '\t' || c == '\r' || c == '\n') { _i++; continue; }
                    break;
                }
            }

            public object ParseValue(int depth)
            {
                if (depth > MaxDepth) throw Error("JSON nesting too deep");
                SkipWhitespace();
                if (End) throw Error("unexpected end of JSON");
                char c = _s[_i];
                switch (c)
                {
                    case '{': return ParseObject(depth + 1);
                    case '[': return ParseArray(depth + 1);
                    case '"': return ParseString();
                    case 't': Expect("true"); return true;
                    case 'f': Expect("false"); return false;
                    case 'n': Expect("null"); return null;
                    default:
                        if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber();
                        throw Error("unexpected character '" + c + "'");
                }
            }

            private Dictionary<string, object> ParseObject(int depth)
            {
                Dictionary<string, object> obj = new Dictionary<string, object>(StringComparer.Ordinal);
                _i++; // '{'
                SkipWhitespace();
                if (!End && _s[_i] == '}') { _i++; return obj; }
                while (true)
                {
                    SkipWhitespace();
                    if (End || _s[_i] != '"') throw Error("expected object key string");
                    string key = ParseString();
                    SkipWhitespace();
                    if (End || _s[_i] != ':') throw Error("expected ':' after key \"" + key + "\"");
                    _i++;
                    obj[key] = ParseValue(depth);
                    SkipWhitespace();
                    if (End) throw Error("unterminated object");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == '}') { _i++; return obj; }
                    throw Error("expected ',' or '}' in object");
                }
            }

            private List<object> ParseArray(int depth)
            {
                List<object> arr = new List<object>();
                _i++; // '['
                SkipWhitespace();
                if (!End && _s[_i] == ']') { _i++; return arr; }
                while (true)
                {
                    arr.Add(ParseValue(depth));
                    SkipWhitespace();
                    if (End) throw Error("unterminated array");
                    if (_s[_i] == ',') { _i++; continue; }
                    if (_s[_i] == ']') { _i++; return arr; }
                    throw Error("expected ',' or ']' in array");
                }
            }

            private string ParseString()
            {
                StringBuilder sb = new StringBuilder();
                _i++; // opening quote
                while (_i < _s.Length)
                {
                    char c = _s[_i++];
                    if (c == '"') return sb.ToString();
                    if (c != '\\') { sb.Append(c); continue; }
                    if (_i >= _s.Length) throw Error("unterminated escape");
                    char esc = _s[_i++];
                    switch (esc)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u':
                            if (_i + 4 > _s.Length) throw Error("truncated \\u escape");
                            int code;
                            if (!int.TryParse(_s.Substring(_i, 4), NumberStyles.HexNumber,
                                              CultureInfo.InvariantCulture, out code))
                                throw Error("invalid \\u escape");
                            sb.Append((char)code);
                            _i += 4;
                            break;
                        default: throw Error("invalid escape '\\" + esc + "'");
                    }
                }
                throw Error("unterminated string");
            }

            private object ParseNumber()
            {
                int start = _i;
                if (!End && _s[_i] == '-') _i++;
                while (!End && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                if (!End && _s[_i] == '.')
                {
                    _i++;
                    while (!End && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                }
                if (!End && (_s[_i] == 'e' || _s[_i] == 'E'))
                {
                    _i++;
                    if (!End && (_s[_i] == '+' || _s[_i] == '-')) _i++;
                    while (!End && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                }
                string token = _s.Substring(start, _i - start);
                double value;
                if (!double.TryParse(token, NumberStyles.Float, CultureInfo.InvariantCulture, out value))
                    throw Error("invalid number '" + token + "'");
                return value;
            }

            private void Expect(string literal)
            {
                if (_i + literal.Length > _s.Length ||
                    string.CompareOrdinal(_s, _i, literal, 0, literal.Length) != 0)
                    throw Error("expected '" + literal + "'");
                _i += literal.Length;
            }
        }
    }

    // ---------------------------------------------------------------------
    // Command line options.
    // ---------------------------------------------------------------------
    internal sealed class Options
    {
        public string Url = "http://127.0.0.1:8765/";
        public string LogPath;
        public string UserDataDir;
        public int RetryCount = 3;
        public int RetryDelayMs = 3000;
        public bool Transparent;
        public bool DevTools;

        public static string DefaultLogPath(string baseDir)
        {
            return Path.Combine(baseDir, "lumen-desktop-host.log");
        }

        public static Options Parse(string[] args, string baseDir)
        {
            Options o = new Options();
            o.LogPath = DefaultLogPath(baseDir);
            o.UserDataDir = Path.Combine(baseDir, "userdata");
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                switch (a)
                {
                    case "--url":
                        o.Url = RequireValue(args, ref i, a);
                        break;
                    case "--log":
                        o.LogPath = RequireValue(args, ref i, a);
                        break;
                    case "--user-data-dir":
                        o.UserDataDir = RequireValue(args, ref i, a);
                        break;
                    case "--retry":
                        o.RetryCount = ParseInt(RequireValue(args, ref i, a), a, 0, 100);
                        break;
                    case "--retry-delay":
                        o.RetryDelayMs = ParseInt(RequireValue(args, ref i, a), a, 100, 60000);
                        break;
                    case "--transparent":
                        o.Transparent = true;
                        break;
                    case "--devtools":
                        o.DevTools = true;
                        break;
                    case "--help":
                    case "-h":
                    case "/?":
                        throw new ArgumentException(Usage());
                    default:
                        throw new ArgumentException("unknown argument \"" + a + "\"\r\n" + Usage());
                }
            }
            Uri uri;
            if (!Uri.TryCreate(o.Url, UriKind.Absolute, out uri))
                throw new ArgumentException("--url is not an absolute URI: " + o.Url);
            if (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeFile)
                throw new ArgumentException("--url must be http, https or file: " + o.Url);
            if (string.IsNullOrEmpty(o.LogPath)) o.LogPath = DefaultLogPath(baseDir);
            if (string.IsNullOrEmpty(o.UserDataDir)) o.UserDataDir = Path.Combine(baseDir, "userdata");
            return o;
        }

        public static string Usage()
        {
            return "usage: LumenDesktopHost.exe [options]\r\n" +
                   "  --url <url>            page to load (default http://127.0.0.1:8765/)\r\n" +
                   "  --log <path>           log file (default <exeDir>\\lumen-desktop-host.log)\r\n" +
                   "  --user-data-dir <dir>  WebView2 user data folder (default <exeDir>\\userdata)\r\n" +
                   "  --retry <n>            navigation retries after the first failure (default 3)\r\n" +
                   "  --retry-delay <ms>     delay between navigation retries (default 3000)\r\n" +
                   "  --transparent          transparent WebView2 background (default opaque #0B0C0E)\r\n" +
                   "  --devtools             enable DevTools / default context menus\r\n" +
                   "  --help                 show this text";
        }

        private static string RequireValue(string[] args, ref int i, string option)
        {
            if (i + 1 >= args.Length) throw new ArgumentException(option + " requires a value");
            i++;
            return args[i];
        }

        private static int ParseInt(string text, string option, int min, int max)
        {
            int value;
            if (!int.TryParse(text, NumberStyles.Integer, CultureInfo.InvariantCulture, out value))
                throw new ArgumentException(option + " expects an integer, got \"" + text + "\"");
            if (value < min || value > max)
                throw new ArgumentException(option + " must be in [" + min + ".." + max + "], got " + value);
            return value;
        }
    }

    // ---------------------------------------------------------------------
    // SynchronizationContext that marshals continuations back to the UI
    // thread through a hidden message-only window. The WebView2 async API
    // needs a message pump on the thread that owns the controller, and the
    // continuations must resume on that same thread.
    // ---------------------------------------------------------------------
    internal sealed class UiSyncContext : SynchronizationContext
    {
        private readonly IntPtr _hwnd;
        private readonly Queue<KeyValuePair<SendOrPostCallback, object>> _queue =
            new Queue<KeyValuePair<SendOrPostCallback, object>>();
        private readonly object _gate = new object();
        private readonly int _uiThreadId;

        public UiSyncContext(IntPtr hwnd)
        {
            _hwnd = hwnd;
            _uiThreadId = Thread.CurrentThread.ManagedThreadId;
        }

        public int UiThreadId
        {
            get { return _uiThreadId; }
        }

        public override void Post(SendOrPostCallback d, object state)
        {
            if (d == null) throw new ArgumentNullException("d");
            lock (_gate)
            {
                _queue.Enqueue(new KeyValuePair<SendOrPostCallback, object>(d, state));
            }
            Native.PostMessageW(_hwnd, Native.WM_SYNC_TICK, IntPtr.Zero, IntPtr.Zero);
        }

        public override void Send(SendOrPostCallback d, object state)
        {
            if (d == null) throw new ArgumentNullException("d");
            if (Thread.CurrentThread.ManagedThreadId == _uiThreadId)
            {
                d(state);
                return;
            }
            using (ManualResetEventSlim done = new ManualResetEventSlim(false))
            {
                Exception captured = null;
                Post(delegate(object ignored)
                {
                    try { d(state); }
                    catch (Exception ex) { captured = ex; }
                    finally { done.Set(); }
                }, null);
                if (!done.Wait(30000))
                    throw new TimeoutException("UiSyncContext.Send timed out waiting for the UI thread");
                if (captured != null)
                    throw new InvalidOperationException("UiSyncContext.Send callback failed", captured);
            }
        }

        // Called from the pump window's WndProc.
        public void Drain()
        {
            while (true)
            {
                KeyValuePair<SendOrPostCallback, object> item;
                lock (_gate)
                {
                    if (_queue.Count == 0) return;
                    item = _queue.Dequeue();
                }
                try
                {
                    item.Key(item.Value);
                }
                catch (Exception ex)
                {
                    Log.Error("unhandled exception in UI continuation: " + ex);
                }
            }
        }
    }

    // ---------------------------------------------------------------------
    // The application: one Progman child HWND + one WebView2 controller.
    // ---------------------------------------------------------------------
    internal sealed class HostApp
    {
        private struct RectSpec
        {
            public int X;
            public int Y;
            public int W;
            public int H;
            public int R;
        }

        private const string HostClassName = "LumenDesktopHost";
        private const string PumpClassName = "LumenDesktopHostPump";
        private const string WindowTitle = "LumenDesktopHost";
        private const int MaxRectsPerMessage = 512;
        private const int InitAttempts = 8;
        private const int InitRetryDelayMs = 2000;
        private const int DefaultBackgroundR = 0x0B;
        private const int DefaultBackgroundG = 0x0C;
        private const int DefaultBackgroundB = 0x0E;

        private readonly Options _opt;
        private readonly UiSyncContext _sync;

        private IntPtr _hostHwnd = IntPtr.Zero;
        private CoreWebView2Controller _controller;
        private int _clientWidth;
        private int _clientHeight;
        private int _shutdownState;
        private int _navAttempt;
        private bool _hasLoaded;
        private int _regionKind; // 0 none, 1 empty, 2 cards, 3 full
        private int _exitCodeValue;

        // WndProc delegates must be kept alive for the lifetime of the process.
        private static readonly Native.WndProcDelegate HostWndProcDelegate = HostWndProc;
        private static readonly Native.WndProcDelegate PumpWndProcDelegate = PumpWndProc;
        private static HostApp _instance;
        private static UiSyncContext _pumpSync;

        public HostApp(Options opt, UiSyncContext sync)
        {
            _opt = opt;
            _sync = sync;
            _instance = this;
        }

        public int ExitCode { get { return _exitCodeValue; } }
        public IntPtr HostHwnd { get { return _hostHwnd; } }

        public void RunOnUi(Action action)
        {
            if (action == null) return;
            if (Thread.CurrentThread.ManagedThreadId == _sync.UiThreadId)
            {
                try { action(); }
                catch (Exception ex) { Log.Error("unhandled exception on UI thread: " + ex); }
                return;
            }
            _sync.Post(delegate
            {
                try { action(); }
                catch (Exception ex) { Log.Error("unhandled exception on UI thread: " + ex); }
            }, null);
        }

        // ---------------- window creation ----------------

        public bool CreateHostWindow()
        {
            IntPtr progman = Native.FindWindowW("Progman", null);
            Log.Info("progman hwnd=" + Native.Hex(progman) + " class=\"" + Native.ClassOf(progman) +
                     "\" text=\"" + Native.TextOf(progman) + "\"");
            if (progman == IntPtr.Zero)
            {
                Log.Error("Progman window not found; cannot create a desktop-layer child");
                return false;
            }

            IntPtr hInstance = Native.GetModuleHandleW(null);
            Native.WNDCLASS wc = new Native.WNDCLASS();
            wc.style = 0x0003; // CS_HREDRAW | CS_VREDRAW
            wc.lpfnWndProc = Marshal.GetFunctionPointerForDelegate(HostWndProcDelegate);
            wc.hInstance = hInstance;
            wc.hCursor = Native.LoadCursorW(IntPtr.Zero, new IntPtr(32512)); // IDC_ARROW
            wc.hbrBackground = Native.CreateSolidBrush(0x000E0C0B); // COLORREF BGR of #0B0C0E
            wc.lpszClassName = HostClassName;
            ushort atom = Native.RegisterClassW(ref wc);
            int regErr = Marshal.GetLastWin32Error();
            Log.Info("RegisterClass(" + HostClassName + ") atom=" + atom + " err=" + regErr);
            if (atom == 0)
            {
                Log.Error("RegisterClass failed err=" + regErr);
                return false;
            }

            // Work area of the primary monitor, in physical pixels.
            Native.RECT workArea;
            if (!Native.SystemParametersInfoW(Native.SPI_GETWORKAREA, 0, out workArea, 0))
            {
                workArea = new Native.RECT();
                workArea.Right = Native.GetSystemMetrics(Native.SM_CXSCREEN);
                workArea.Bottom = Native.GetSystemMetrics(Native.SM_CYSCREEN);
                Log.Warn("SPI_GETWORKAREA failed; falling back to full screen rect");
            }
            Log.Info("workArea=" + workArea + " size=" + workArea.Width + "x" + workArea.Height +
                     " screen=" + Native.GetSystemMetrics(Native.SM_CXSCREEN) + "x" +
                     Native.GetSystemMetrics(Native.SM_CYSCREEN));

            // A WS_CHILD window's position is relative to its parent's client
            // area; map the work-area origin into Progman client coordinates.
            Native.POINT progmanOrigin = new Native.POINT();
            Native.ClientToScreen(progman, ref progmanOrigin);
            int childX = workArea.Left - progmanOrigin.X;
            int childY = workArea.Top - progmanOrigin.Y;
            int width = workArea.Width;
            int height = workArea.Height;
            Log.Info("progmanClientOrigin=" + progmanOrigin + " hostChildPos=(" + childX + "," + childY + ")");

            long style = Native.WS_CHILD | Native.WS_CLIPSIBLINGS | Native.WS_CLIPCHILDREN;
            long exStyle = Native.WS_EX_NOACTIVATE | Native.WS_EX_TOOLWINDOW;
            IntPtr hwnd = Native.CreateWindowExW((int)exStyle, HostClassName, WindowTitle, (int)style,
                childX, childY, width, height, progman, IntPtr.Zero, hInstance, IntPtr.Zero);
            int createErr = Marshal.GetLastWin32Error();
            if (hwnd == IntPtr.Zero)
            {
                Log.Error("CreateWindowExW failed err=" + createErr);
                return false;
            }
            _hostHwnd = hwnd;
            Log.Info("host hwnd=" + Native.Hex(hwnd) + " createErr=" + createErr +
                     " actualParent=" + Native.Hex(Native.GetParent(hwnd)) +
                     " progman=" + Native.Hex(progman));

            // Requirement: the host must never block the desktop before the
            // page has reported its card rects -> start with an EMPTY region.
            ApplyEmptyRegion("initial");

            // Show and put it on top of Progman's children (above DefView, the
            // icon list, mpv and WorkerW). WS_EX_NOACTIVATE + child style means
            // no taskbar button, no Alt+Tab entry, no activation.
            Native.SetWindowPos(hwnd, Native.HWND_TOP, childX, childY, width, height,
                Native.SWP_NOACTIVATE | Native.SWP_SHOWWINDOW | Native.SWP_FRAMECHANGED);
            Native.ShowWindow(hwnd, Native.SW_SHOWNOACTIVATE);

            Native.RECT client;
            Native.GetClientRect(hwnd, out client);
            _clientWidth = client.Width;
            _clientHeight = client.Height;
            Log.Stage("HOST_CREATED host=" + Native.Hex(hwnd) +
                      " parent=" + Native.Hex(Native.GetParent(hwnd)) +
                      " progman=" + Native.Hex(progman) +
                      " rect=" + RectToString(hwnd) +
                      " client=" + _clientWidth + "x" + _clientHeight +
                      " style=0x" + ((long)Native.GetWindowLongPtrW(hwnd, Native.GWL_STYLE)).ToString("X") +
                      " exStyle=0x" + ((long)Native.GetWindowLongPtrW(hwnd, Native.GWL_EXSTYLE)).ToString("X") +
                      " visible=" + Native.IsWindowVisible(hwnd) +
                      " dpiCtx=" + Native.DpiContextName(Native.GetWindowDpiAwarenessContext(hwnd)));
            Log.Info("progman children: " + DescribeProgmanChildren(progman));
            return true;
        }

        private static string DescribeProgmanChildren(IntPtr progman)
        {
            try
            {
                StringBuilder sb = new StringBuilder();
                IntPtr child = Native.GetWindow(progman, 5 /* GW_CHILD */);
                int guard = 0;
                while (child != IntPtr.Zero && guard < 16)
                {
                    if (sb.Length > 0) sb.Append(", ");
                    sb.Append(Native.ClassOf(child)).Append("(").Append(Native.Hex(child)).Append(")");
                    child = Native.GetWindow(child, 2 /* GW_HWNDNEXT */);
                    guard++;
                }
                if (sb.Length == 0) return "<none>";
                return sb.ToString();
            }
            catch (Exception ex)
            {
                return "<error: " + ex.Message + ">";
            }
        }

        private static string RectToString(IntPtr hwnd)
        {
            Native.RECT r;
            if (!Native.GetWindowRect(hwnd, out r)) return "rect=<error>";
            return "rect=" + r;
        }

        // ---------------- region management ----------------

        private double GetRasterizationScale()
        {
            try
            {
                if (_controller != null)
                {
                    double scale = _controller.RasterizationScale;
                    if (scale > 0.1 && scale < 8.0) return scale;
                }
            }
            catch (Exception ex)
            {
                Log.Warn("could not read RasterizationScale: " + ex.Message);
            }
            return 1.0;
        }

        private static void InvalidateHost(IntPtr hwnd)
        {
            Native.RedrawWindow(hwnd, IntPtr.Zero, IntPtr.Zero,
                Native.RDW_INVALIDATE | Native.RDW_ERASE | Native.RDW_ALLCHILDREN);
        }

        private void ApplyEmptyRegion(string source)
        {
            if (_hostHwnd == IntPtr.Zero) return;
            IntPtr rgn = Native.CreateRectRgn(0, 0, 0, 0);
            if (rgn == IntPtr.Zero)
            {
                int err = Marshal.GetLastWin32Error();
                Log.Error("CreateRectRgn(empty) failed err=" + err);
                return;
            }
            if (!Native.SetWindowRgn(_hostHwnd, rgn, true))
            {
                int err = Marshal.GetLastWin32Error();
                Native.DeleteObject(rgn);
                Log.Error("SetWindowRgn(empty) failed err=" + err);
                return;
            }
            _regionKind = 1;
            Log.Region("mode=empty source=" + source + " count=0 " + RectToString(_hostHwnd));
            InvalidateHost(_hostHwnd);
        }

        private void ApplyFullRegion(string source)
        {
            if (_hostHwnd == IntPtr.Zero) return;
            // Passing IntPtr.Zero removes the window region entirely, so the
            // whole work area receives mouse input (needed for drag capture
            // that starts on a card and continues across the gaps).
            if (!Native.SetWindowRgn(_hostHwnd, IntPtr.Zero, true))
            {
                int err = Marshal.GetLastWin32Error();
                Log.Error("SetWindowRgn(full) failed err=" + err);
                return;
            }
            _regionKind = 3;
            Log.Region("mode=full source=" + source + " count=0 " + RectToString(_hostHwnd));
            InvalidateHost(_hostHwnd);
        }

        private void ApplyCardsRegion(List<object> rawRects, string source)
        {
            if (_hostHwnd == IntPtr.Zero) return;
            if (rawRects == null) rawRects = new List<object>();

            Native.RECT client;
            Native.GetClientRect(_hostHwnd, out client);
            int winW = client.Width;
            int winH = client.Height;
            double scale = GetRasterizationScale();

            List<RectSpec> accepted = new List<RectSpec>();
            int rejected = 0;
            int dropped = 0;
            for (int i = 0; i < rawRects.Count; i++)
            {
                if (accepted.Count >= MaxRectsPerMessage)
                {
                    dropped = rawRects.Count - i;
                    Log.Warn("region: too many rects, ignoring the remaining " + dropped);
                    break;
                }
                Dictionary<string, object> entry = rawRects[i] as Dictionary<string, object>;
                double x, y, w, h, r;
                if (entry == null ||
                    !Json.TryGetNumber(entry, "x", out x) || !Json.TryGetNumber(entry, "y", out y) ||
                    !Json.TryGetNumber(entry, "w", out w) || !Json.TryGetNumber(entry, "h", out h))
                {
                    rejected++;
                    continue;
                }
                if (!Json.TryGetNumber(entry, "r", out r)) r = 0;

                long px = (long)Math.Round(x * scale);
                long py = (long)Math.Round(y * scale);
                long pw = (long)Math.Round(w * scale);
                long ph = (long)Math.Round(h * scale);
                long pr = (long)Math.Round(r * scale);

                // Clamp to the window client area.
                if (px < 0) { pw += px; px = 0; }
                if (py < 0) { ph += py; py = 0; }
                if (px + pw > winW) pw = winW - px;
                if (py + ph > winH) ph = winH - py;
                if (pw < 1 || ph < 1 || px >= winW || py >= winH)
                {
                    rejected++;
                    continue;
                }
                if (pr < 0) pr = 0;
                long maxRadius = Math.Min(pw, ph) / 2;
                if (pr > maxRadius) pr = maxRadius;

                RectSpec spec = new RectSpec();
                spec.X = (int)px;
                spec.Y = (int)py;
                spec.W = (int)pw;
                spec.H = (int)ph;
                spec.R = (int)pr;
                accepted.Add(spec);
            }

            if (accepted.Count == 0)
            {
                Log.Warn("region: no valid card rects (rejected=" + rejected + "); applying empty region");
                ApplyEmptyRegion(source + " (cards,0)");
                return;
            }

            IntPtr union = Native.CreateRectRgn(0, 0, 0, 0);
            if (union == IntPtr.Zero)
            {
                Log.Error("CreateRectRgn(union) failed err=" + Marshal.GetLastWin32Error());
                return;
            }
            bool buildFailed = false;
            for (int i = 0; i < accepted.Count; i++)
            {
                RectSpec spec = accepted[i];
                IntPtr rounded = Native.CreateRoundRectRgn(spec.X, spec.Y,
                    spec.X + spec.W + 1, spec.Y + spec.H + 1, spec.R * 2, spec.R * 2);
                if (rounded == IntPtr.Zero)
                {
                    Log.Error("CreateRoundRectRgn failed err=" + Marshal.GetLastWin32Error());
                    buildFailed = true;
                    break;
                }
                int combined = Native.CombineRgn(union, union, rounded, Native.RGN_OR);
                Native.DeleteObject(rounded);
                if (combined == Native.ERROR)
                {
                    Log.Error("CombineRgn(RGN_OR) failed err=" + Marshal.GetLastWin32Error());
                    buildFailed = true;
                    break;
                }
            }
            if (buildFailed)
            {
                Native.DeleteObject(union);
                return;
            }

            if (!Native.SetWindowRgn(_hostHwnd, union, true))
            {
                int err = Marshal.GetLastWin32Error();
                Native.DeleteObject(union);
                Log.Error("SetWindowRgn(cards) failed err=" + err);
                return;
            }
            _regionKind = 2;

            Log.Region("mode=cards source=" + source + " count=" + accepted.Count +
                       " rejected=" + rejected + " scale=" + scale.ToString("0.###", CultureInfo.InvariantCulture) +
                       " rects=[" + FormatRects(accepted) + "] bbox=" + BoundingBox(accepted));
            InvalidateHost(_hostHwnd);
        }

        private static string FormatRects(List<RectSpec> rects)
        {
            StringBuilder sb = new StringBuilder();
            int shown = Math.Min(rects.Count, 12);
            for (int i = 0; i < shown; i++)
            {
                if (i > 0) sb.Append(';');
                RectSpec r = rects[i];
                sb.Append(r.X).Append(',').Append(r.Y).Append(',').Append(r.W).Append(',')
                  .Append(r.H).Append(',').Append(r.R);
            }
            if (rects.Count > shown) sb.Append(";...");
            return sb.ToString();
        }

        private static string BoundingBox(List<RectSpec> rects)
        {
            int left = int.MaxValue, top = int.MaxValue, right = int.MinValue, bottom = int.MinValue;
            for (int i = 0; i < rects.Count; i++)
            {
                RectSpec r = rects[i];
                if (r.X < left) left = r.X;
                if (r.Y < top) top = r.Y;
                if (r.X + r.W > right) right = r.X + r.W;
                if (r.Y + r.H > bottom) bottom = r.Y + r.H;
            }
            return "(" + left + "," + top + "," + (right - left) + "," + (bottom - top) + ")";
        }

        // ---------------- WebView2 ----------------

        public async void StartAsync()
        {
            try
            {
                if (_hostHwnd == IntPtr.Zero)
                {
                    FailClosed("host window missing", 3);
                    return;
                }

                string runtimeVersion;
                try
                {
                    runtimeVersion = CoreWebView2Environment.GetAvailableBrowserVersionString(null);
                }
                catch (Exception ex)
                {
                    Log.Error("WebView2 Runtime not available: " + ex.Message);
                    FailClosed("WebView2 Runtime missing", 4);
                    return;
                }
                Log.Info("webview2 runtime=" + (runtimeVersion == null ? "<unknown>" : runtimeVersion));

                Directory.CreateDirectory(_opt.UserDataDir);
                Log.Info("userDataDir=" + _opt.UserDataDir);
                Log.Info("initializing WebView2 (up to " + InitAttempts + " attempts; a previous " +
                         "host instance can hold the user data folder for a few seconds after exit)");
                CoreWebView2EnvironmentOptions envOptions = new CoreWebView2EnvironmentOptions();
                bool initialized = false;
                Exception lastInitError = null;
                for (int attempt = 1; attempt <= InitAttempts; attempt++)
                {
                    if (_shutdownState != 0) return;
                    bool attemptFailed = false;
                    try
                    {
                        CoreWebView2Environment env =
                            await CoreWebView2Environment.CreateAsync(null, _opt.UserDataDir, envOptions);
                        Log.Stage("ENV_READY browser=" + env.BrowserVersionString + " attempt=" + attempt);
                        Log.Info("creating controller for host=" + Native.Hex(_hostHwnd));
                        _controller = await env.CreateCoreWebView2ControllerAsync(_hostHwnd);
                        initialized = true;
                        Log.Stage("CONTROLLER_READY host=" + Native.Hex(_hostHwnd) +
                                  " controllerParent=" + Native.Hex(_controller.ParentWindow) +
                                  " bounds=" + _controller.Bounds +
                                  " rasterizationScale=" +
                                  _controller.RasterizationScale.ToString("0.###", CultureInfo.InvariantCulture) +
                                  " attempt=" + attempt);
                    }
                    catch (Exception ex)
                    {
                        lastInitError = ex;
                        attemptFailed = true;
                        Log.Warn("WebView2 init attempt " + attempt + "/" + InitAttempts +
                                 " failed: " + CompactException(ex));
                    }
                    if (initialized) break;
                    if (attemptFailed && attempt < InitAttempts)
                    {
                        Log.Info("retrying WebView2 init in " + InitRetryDelayMs + " ms");
                        await Task.Delay(InitRetryDelayMs);
                    }
                }
                if (!initialized)
                {
                    Log.Error("WebView2 initialization failed after " + InitAttempts + " attempts: " + lastInitError);
                    FailClosed("WebView2 initialization failed", 4);
                    return;
                }
                if (_shutdownState != 0)
                {
                    SafeCloseController();
                    return;
                }

                _controller.DefaultBackgroundColor = _opt.Transparent
                    ? Color.Transparent
                    : Color.FromArgb(DefaultBackgroundR, DefaultBackgroundG, DefaultBackgroundB);
                _controller.Bounds = new Rectangle(0, 0, _clientWidth, _clientHeight);
                try { _controller.AllowExternalDrop = false; }
                catch (Exception ex) { Log.Warn("AllowExternalDrop unavailable: " + ex.Message); }
                _controller.IsVisible = true;

                CoreWebView2 core = _controller.CoreWebView2;
                if (core == null)
                {
                    FailClosed("CoreWebView2 is null after controller creation", 4);
                    return;
                }

                ConfigureSettings(core.Settings);

                core.NavigationStarting += OnNavigationStarting;
                core.NavigationCompleted += OnNavigationCompleted;
                core.SourceChanged += OnSourceChanged;
                core.NewWindowRequested += OnNewWindowRequested;
                core.ProcessFailed += OnProcessFailed;
                core.WebMessageReceived += OnWebMessageReceived;

                Log.Info("initial region kind=" + RegionKindName() +
                         " (desktop stays click-through until the page reports card rects)");
                Navigate(1);
            }
            catch (Exception ex)
            {
                Log.Error("WebView2 initialization failed: " + ex);
                FailClosed("WebView2 initialization failed", 4);
            }
        }

        private void ConfigureSettings(CoreWebView2Settings settings)
        {
            if (settings == null) return;
            try
            {
                settings.IsWebMessageEnabled = true;
                settings.AreDefaultContextMenusEnabled = _opt.DevTools;
                settings.AreDevToolsEnabled = _opt.DevTools;
                settings.IsStatusBarEnabled = false;
                settings.IsZoomControlEnabled = false;
                settings.AreBrowserAcceleratorKeysEnabled = false;
                settings.IsSwipeNavigationEnabled = false;
                Log.Info("settings: webMessage=on contextMenus=" + _opt.DevTools + " devtools=" + _opt.DevTools +
                         " acceleratorKeys=off zoom=off swipe=off");
            }
            catch (Exception ex)
            {
                Log.Warn("could not apply WebView2 settings: " + ex.Message);
            }
        }

        private string RegionKindName()
        {
            switch (_regionKind)
            {
                case 1: return "empty";
                case 2: return "cards";
                case 3: return "full";
                default: return "none";
            }
        }

        private void Navigate(int attempt)
        {
            if (_shutdownState != 0 || _controller == null) return;
            _navAttempt = attempt;
            Log.Info("navigate attempt=" + attempt + "/" + (_opt.RetryCount + 1) + " url=" + _opt.Url);
            try
            {
                _controller.CoreWebView2.Navigate(_opt.Url);
            }
            catch (Exception ex)
            {
                OnNavigationFailed("Navigate() threw: " + ex.Message);
            }
        }

        private void OnNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e)
        {
            try
            {
                Log.Info("navigation starting url=" + e.Uri + " redirected=" + e.IsRedirected +
                         " attempt=" + _navAttempt);
            }
            catch (Exception ex)
            {
                Log.Warn("NavigationStarting handler failed: " + ex.Message);
            }
        }

        private void OnNavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (e.IsSuccess)
            {
                _hasLoaded = true;
                Log.Stage("NAV_COMPLETED isSuccess=True attempt=" + _navAttempt + " url=" + _opt.Url);
                return;
            }
            Log.Stage("NAV_COMPLETED isSuccess=False webError=" + e.WebErrorStatus +
                      " attempt=" + _navAttempt + " url=" + _opt.Url);
            OnNavigationFailed("webError=" + e.WebErrorStatus);
        }

        private void OnSourceChanged(object sender, CoreWebView2SourceChangedEventArgs e)
        {
            try
            {
                if (_controller != null && _controller.CoreWebView2 != null)
                    Log.Info("source changed url=" + _controller.CoreWebView2.Source);
            }
            catch { }
        }

        private void OnNewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            try
            {
                e.Handled = true;
                Log.Warn("blocked new-window request uri=" + e.Uri);
            }
            catch (Exception ex)
            {
                Log.Warn("NewWindowRequested handler failed: " + ex.Message);
            }
        }

        private void OnProcessFailed(object sender, CoreWebView2ProcessFailedEventArgs e)
        {
            try
            {
                Log.Error("WebView2 process failed kind=" + e.ProcessFailedKind);
                if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited)
                    FailClosed("WebView2 browser process exited", 5);
                else
                    Log.Warn("render process failure; leaving recovery to WebView2/next navigation");
            }
            catch (Exception ex)
            {
                Log.Error("ProcessFailed handler failed: " + ex.Message);
            }
        }

        private void OnNavigationFailed(string reason)
        {
            if (_shutdownState != 0) return;
            Log.Error("navigation failed: " + reason + " (attempt " + _navAttempt + "/" + (_opt.RetryCount + 1) + ")");
            if (_hasLoaded)
            {
                Log.Warn("page had loaded before; not exiting on this navigation failure");
                return;
            }
            if (_navAttempt <= _opt.RetryCount)
            {
                Log.Info("retrying navigation in " + _opt.RetryDelayMs + " ms");
                Task.Delay(_opt.RetryDelayMs).ContinueWith(delegate
                {
                    RunOnUi(delegate
                    {
                        if (_shutdownState == 0) Navigate(_navAttempt + 1);
                    });
                });
                return;
            }
            Log.Stage("NAV_FAILED_FATAL attempts=" + _navAttempt + " url=" + _opt.Url);
            FailClosed("initial navigation failed", 2);
        }

        // ---------------- JS -> host region protocol ----------------

        private void OnWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            string raw;
            try
            {
                raw = e.WebMessageAsJson;
            }
            catch (Exception ex)
            {
                Log.Warn("WebMessageReceived: cannot read message: " + ex.Message);
                return;
            }
            Log.Info("web message " + Abbreviate(raw, 800));
            try
            {
                object root = Json.Parse(raw);
                string rootString = root as string;
                if (rootString != null)
                {
                    // tolerate pages that post JSON.stringify(msg) strings
                    root = Json.Parse(rootString);
                }
                Dictionary<string, object> msg = root as Dictionary<string, object>;
                if (msg == null)
                {
                    Log.Warn("web message ignored: root is " + Json.DescribeType(root));
                    return;
                }
                string type = Json.GetString(msg, "type");
                if (type != "region")
                {
                    Log.Warn("web message ignored: unknown type=\"" + (type == null ? "<missing>" : type) + "\"");
                    return;
                }
                string mode = Json.GetString(msg, "mode");
                if (mode == "full")
                {
                    RunOnUi(delegate { ApplyFullRegion("page"); });
                    return;
                }
                if (mode == "cards")
                {
                    List<object> rects = Json.GetArray(msg, "rects");
                    RunOnUi(delegate { ApplyCardsRegion(rects, "page"); });
                    return;
                }
                Log.Warn("web message ignored: unknown mode=\"" + (mode == null ? "<missing>" : mode) +
                         "\" (expected \"cards\" or \"full\")");
            }
            catch (Exception ex)
            {
                Log.Warn("web message rejected: " + ex.Message);
            }
        }

        private static string Abbreviate(string text, int max)
        {
            if (text == null) return "<null>";
            text = text.Replace("\r", " ").Replace("\n", " ");
            if (text.Length <= max) return text;
            return text.Substring(0, max) + "...(" + text.Length + " chars)";
        }

        private static string CompactException(Exception ex)
        {
            if (ex == null) return "<none>";
            string text = ex.ToString();
            int cut = text.IndexOfAny(new char[] { '\r', '\n' });
            if (cut > 0) text = text.Substring(0, cut);
            return Abbreviate(text, 320);
        }

        // ---------------- shutdown ----------------

        public void BeginShutdown(string reason)
        {
            if (Interlocked.CompareExchange(ref _shutdownState, 1, 0) != 0) return;
            Log.Stage("SHUTDOWN reason=" + reason);
            try
            {
                SafeCloseController();
                // WebView2 tears its browser process down asynchronously; give
                // the close handshake a short pump before the process exits so
                // helper processes are not left lingering behind us.
                PumpMessages(700);
                // The browser process can respawn briefly while it is torn
                // down, so reap in a couple of passes until the tree is empty.
                int totalReaped = 0;
                int passes = 0;
                long reapDeadline = DateTime.UtcNow.Ticks +
                                    2500 * TimeSpan.TicksPerMillisecond;
                while (DateTime.UtcNow.Ticks < reapDeadline)
                {
                    int reapedNow = ProcessReaper.TerminateDescendants("msedgewebview2");
                    passes++;
                    if (reapedNow == 0) break;
                    totalReaped += reapedNow;
                    Thread.Sleep(120);
                }
                if (totalReaped > 0)
                    Log.Info("reaped " + totalReaped + " WebView2 helper process(es) in " +
                             passes + " pass(es) during shutdown");
            }
            catch (Exception ex)
            {
                Log.Warn("controller shutdown failed: " + ex.Message);
            }
            try
            {
                if (_hostHwnd != IntPtr.Zero && Native.IsWindow(_hostHwnd))
                {
                    if (!Native.DestroyWindow(_hostHwnd))
                        Log.Warn("DestroyWindow(host) failed err=" + Marshal.GetLastWin32Error());
                    _hostHwnd = IntPtr.Zero;
                }
            }
            catch (Exception ex)
            {
                Log.Warn("host window destroy failed: " + ex.Message);
            }
            finally
            {
                // Unconditional: the message loop must terminate even if a
                // step above failed, otherwise the process would linger with
                // an invisible desktop-layer window.
                Native.PostQuitMessage(0);
            }
        }

        private void SafeCloseController()
        {
            CoreWebView2Controller controller = _controller;
            _controller = null;
            if (controller == null) return;
            try
            {
                controller.Close();
                Log.Info("controller closed");
            }
            catch (Exception ex)
            {
                Log.Warn("controller.Close() failed: " + ex.Message);
            }
        }

        private void FailClosed(string reason, int exitCode)
        {
            if (_shutdownState != 0) return;
            _exitCodeValue = exitCode;
            Log.Error("fatal: " + reason + " (exit code " + exitCode + ")");
            RunOnUi(delegate { BeginShutdown("fatal: " + reason); });
        }

        public void SetExitCode(int code)
        {
            _exitCodeValue = code;
        }

        private static void PumpMessages(int milliseconds)
        {
            long deadline = DateTime.UtcNow.Ticks + milliseconds * TimeSpan.TicksPerMillisecond;
            Native.MSG msg;
            while (DateTime.UtcNow.Ticks < deadline)
            {
                while (Native.PeekMessageW(out msg, IntPtr.Zero, 0, 0, Native.PM_REMOVE))
                {
                    if (msg.message == Native.WM_QUIT) return;
                    Native.TranslateMessage(ref msg);
                    Native.DispatchMessageW(ref msg);
                }
                Thread.Sleep(10);
            }
        }

        public void Dispose()
        {
            SafeCloseController();
            if (_hostHwnd != IntPtr.Zero && Native.IsWindow(_hostHwnd))
            {
                try { Native.DestroyWindow(_hostHwnd); } catch { }
                _hostHwnd = IntPtr.Zero;
            }
        }

        // ---------------- window procedures ----------------

        private static IntPtr HostWndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
        {
            HostApp app = _instance;
            try
            {
                switch (msg)
                {
                    case Native.WM_ERASEBKGND:
                        return new IntPtr(1); // WebView2 paints the client area
                    case Native.WM_CLOSE:
                        if (app != null)
                        {
                            Log.Info("WM_CLOSE received on host window");
                            app.BeginShutdown("WM_CLOSE");
                        }
                        return IntPtr.Zero;
                    case Native.WM_DESTROY:
                        Log.Info("WM_DESTROY on host window");
                        Native.PostQuitMessage(0);
                        return IntPtr.Zero;
                    case Native.WM_SIZE:
                        if (app != null) app.OnHostSize(wParam, lParam);
                        break;
                    case Native.WM_DPICHANGED:
                        Log.Warn("WM_DPICHANGED: the host is pinned to the work area captured at startup; " +
                                 "restart the host after a DPI/monitor change");
                        break;
                    case Native.WM_DISPLAYCHANGE:
                    case Native.WM_SETTINGCHANGE:
                        Log.Info("display/settings change message=0x" + msg.ToString("X") +
                                 " (work-area size is fixed at startup; restart to re-fit)");
                        break;
                }
            }
            catch (Exception ex)
            {
                Log.Error("HostWndProc exception msg=0x" + msg.ToString("X") + ": " + ex);
            }
            return Native.DefWindowProcW(hWnd, msg, wParam, lParam);
        }

        private void OnHostSize(IntPtr wParam, IntPtr lParam)
        {
            int width = (int)(lParam.ToInt64() & 0xFFFF);
            int height = (int)((lParam.ToInt64() >> 16) & 0xFFFF);
            if (width <= 0 || height <= 0) return;
            _clientWidth = width;
            _clientHeight = height;
            if (_controller != null)
            {
                try
                {
                    _controller.Bounds = new Rectangle(0, 0, width, height);
                    Log.Info("host resized; controller bounds=" + width + "x" + height);
                }
                catch (Exception ex)
                {
                    Log.Warn("could not update controller bounds: " + ex.Message);
                }
            }
        }

        private static IntPtr PumpWndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
        {
            if (msg == Native.WM_SYNC_TICK)
            {
                UiSyncContext sync = _pumpSync;
                if (sync != null) sync.Drain();
                return IntPtr.Zero;
            }
            return Native.DefWindowProcW(hWnd, msg, wParam, lParam);
        }

        internal static void AttachPump(UiSyncContext sync)
        {
            _pumpSync = sync;
        }

        internal static IntPtr CreatePumpWindow()
        {
            IntPtr hInstance = Native.GetModuleHandleW(null);
            Native.WNDCLASS wc = new Native.WNDCLASS();
            wc.lpfnWndProc = Marshal.GetFunctionPointerForDelegate(PumpWndProcDelegate);
            wc.hInstance = hInstance;
            wc.lpszClassName = PumpClassName;
            ushort atom = Native.RegisterClassW(ref wc);
            if (atom == 0)
            {
                Log.Error("RegisterClass(pump) failed err=" + Marshal.GetLastWin32Error());
                return IntPtr.Zero;
            }
            IntPtr hwnd = Native.CreateWindowExW(0, PumpClassName, "LumenDesktopHostPump", 0,
                0, 0, 0, 0, Native.HWND_MESSAGE, IntPtr.Zero, hInstance, IntPtr.Zero);
            if (hwnd == IntPtr.Zero)
                Log.Error("CreateWindowEx(pump) failed err=" + Marshal.GetLastWin32Error());
            return hwnd;
        }
    }

    // ---------------------------------------------------------------------
    // Entry point.
    // ---------------------------------------------------------------------
    internal static class Program
    {
        private const string AppVersion = "1.0.0";

        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--help" || args[i] == "-h" || args[i] == "/?")
                {
                    Log.Init(Options.DefaultLogPath(baseDir));
                    Log.Info(Options.Usage());
                    return 0;
                }
            }
            Options options;
            try
            {
                options = Options.Parse(args, baseDir);
            }
            catch (Exception ex)
            {
                string fallbackLog = Options.DefaultLogPath(baseDir);
                Log.Init(fallbackLog);
                Log.Error("bad command line: " + ex.Message);
                Log.Error(Options.Usage());
                return 1;
            }

            Log.Init(options.LogPath);
            Log.Info("===== LumenDesktopHost " + AppVersion + " start =====");
            Log.Info("pid=" + Process.GetCurrentProcess().Id + " exe=" + Process.GetCurrentProcess().MainModule.FileName);
            Log.Info("cwd=" + Directory.GetCurrentDirectory());
            Log.Info("args=[" + string.Join(" ", args) + "]");
            Log.Info("processIntegrity=" + Integrity.LevelName() +
                     " (Low => Progman parenting will fail with ERROR_ACCESS_DENIED; run the deployed copy)");
            string jobDetail;
            bool jobOk = JobGuard.Install(out jobDetail);
            if (jobOk) Log.Info("jobguard: " + jobDetail + " (WebView2 helpers cannot outlive the host)");
            else Log.Warn("jobguard: " + jobDetail + " - WebView2 helper processes may outlive the host");
            Log.Info("url=" + options.Url + " log=" + options.LogPath +
                     " userDataDir=" + options.UserDataDir + " retry=" + options.RetryCount +
                     " retryDelayMs=" + options.RetryDelayMs + " transparent=" + options.Transparent);

            AppDomain.CurrentDomain.UnhandledException += delegate (object sender, UnhandledExceptionEventArgs e)
            {
                Log.Error("unhandled AppDomain exception: " + e.ExceptionObject);
            };
            TaskScheduler.UnobservedTaskException += delegate (object sender, UnobservedTaskExceptionEventArgs e)
            {
                Log.Error("unobserved task exception: " + e.Exception);
                e.SetObserved();
            };

            // DPI awareness must be set before any window and before WebView2
            // environment creation so the child window is not bitmap-stretched.
            bool dpiOk = false;
            try
            {
                dpiOk = Native.SetProcessDpiAwarenessContext(Native.DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
                if (!dpiOk) dpiOk = Native.SetProcessDPIAware();
            }
            catch (Exception ex)
            {
                Log.Warn("DPI awareness setup failed: " + ex.Message);
            }
            Log.Info("dpiAwarenessSet=" + dpiOk + " threadDpi=" +
                     Native.DpiContextName(Native.GetThreadDpiAwarenessContext()));

            IntPtr pump = HostApp.CreatePumpWindow();
            if (pump == IntPtr.Zero)
            {
                Log.Error("cannot create the UI message-pump window");
                return 3;
            }
            UiSyncContext sync = new UiSyncContext(pump);
            HostApp.AttachPump(sync);
            SynchronizationContext.SetSynchronizationContext(sync);

            HostApp app = new HostApp(options, sync);
            int exitCode;
            try
            {
                if (!app.CreateHostWindow())
                {
                    Log.Error("host window creation failed; exiting");
                    Log.Info("===== LumenDesktopHost exit code=3 =====");
                    return 3;
                }
                app.StartAsync();
                Log.Info("entering message loop");
                int getMessageResult = RunMessageLoop();
                if (getMessageResult < 0)
                    Log.Error("GetMessage failed err=" + Marshal.GetLastWin32Error());
            }
            catch (Exception ex)
            {
                Log.Error("fatal unhandled exception in Main: " + ex);
                app.SetExitCode(6);
            }
            finally
            {
                try { app.Dispose(); }
                catch (Exception ex) { Log.Warn("dispose failed: " + ex.Message); }
                try
                {
                    if (pump != IntPtr.Zero && Native.IsWindow(pump)) Native.DestroyWindow(pump);
                }
                catch { }
            }
            exitCode = app.ExitCode;
            Log.Info("===== LumenDesktopHost exit code=" + exitCode + " =====");
            return exitCode;
        }

        private static int RunMessageLoop()
        {
            Native.MSG msg;
            while (true)
            {
                int result = Native.GetMessageW(out msg, IntPtr.Zero, 0, 0);
                if (result == 0) return 0;
                if (result == -1) return -1;
                Native.TranslateMessage(ref msg);
                Native.DispatchMessageW(ref msg);
            }
        }
    }
}
