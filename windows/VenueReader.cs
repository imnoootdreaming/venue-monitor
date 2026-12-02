using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Web.Script.Serialization;

// Read only the rendered WeChat venue table. The only inputs sent are navigation
// back to venue details and the date card which opens the timetable.
class VenueReader
{
    const string Venue = "翔安校区羽毛球场";
    static IntPtr handle;
    static AutomationElement root;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    [StructLayout(LayoutKind.Sequential)] struct Rect32 { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out Rect32 r);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);

    static void Attach()
    {
        var windows = AutomationElement.RootElement.FindAll(TreeScope.Children,
            new PropertyCondition(AutomationElement.NameProperty, "厦大体育")).Cast<AutomationElement>()
            .Where(e => Process.GetProcessById(e.Current.ProcessId).ProcessName == "WeChatAppEx").ToList();
        if (windows.Count != 1) throw new Exception("请打开唯一的「厦大体育」小程序窗口并停在翔安羽毛球场馆详情或选择场次页。");
        root = windows[0];
        handle = new IntPtr(root.Current.NativeWindowHandle);
        if (IsIconic(handle)) throw new Exception("小程序已最小化，请还原窗口。");
        RequireForeground();
    }

    static void RequireForeground()
    {
        if (GetForegroundWindow() != handle)
            throw new Exception("小程序在后台，本次跳过，余量未知。");
    }

    static List<AutomationElement> Nodes(string name)
    {
        return root.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.NameProperty, name))
            .Cast<AutomationElement>().Where(e => !e.Current.BoundingRectangle.IsEmpty).ToList();
    }
    static bool Has(string name) { return Nodes(name).Count > 0; }
    static bool LoginPageVisible()
    {
        if (root == null || handle == IntPtr.Zero || IsIconic(handle)) return false;
        var names = root.FindAll(TreeScope.Descendants,
                new PropertyCondition(AutomationElement.IsOffscreenProperty, false))
            .Cast<AutomationElement>().Where(e => !e.Current.BoundingRectangle.IsEmpty)
            .Select(e => e.Current.Name ?? "").ToArray();
        if (names.Any(n => n.Contains("未获取到学校信息"))) return false;
        return names.Any(n => n.Contains("登录已过期") || n.Contains("登录状态失效") || n.Contains("请重新登录"))
            || (names.Contains("校园智慧体育平台") && names.Contains("登录"));
    }
    static AutomationElement One(string name)
    {
        var nodes = Nodes(name);
        if (nodes.Count != 1) throw new Exception("页面未就绪或标记不唯一：" + name);
        return nodes[0];
    }
    static void Wait(Func<bool> ready, string message)
    {
        var timer = Stopwatch.StartNew();
        while (timer.Elapsed.TotalSeconds < 8)
        {
            if (ready()) return;
            Thread.Sleep(250);
        }
        throw new Exception(message);
    }
    static Rect32 Bounds()
    {
        Rect32 r;
        if (!GetWindowRect(handle, out r) || IsIconic(handle)) throw new Exception("无法读取小程序窗口尺寸。");
        return r;
    }
    static Point Center(AutomationElement element)
    {
        var b = element.Current.BoundingRectangle;
        return new Point((int)(b.Left + b.Width / 2), (int)(b.Top + b.Height / 2));
    }
    static void Tap(AutomationElement element)
    {
        Point screen=Center(element);
        var bounds = Bounds();
        if (screen.X <= bounds.Left || screen.X >= bounds.Right || screen.Y <= bounds.Top || screen.Y >= bounds.Bottom)
            throw new Exception("日期控件不在窗口内，请放大窗口。");
        if (!(bool)element.GetCurrentPropertyValue(AutomationElement.IsInvokePatternAvailableProperty))
        {
            var parent = TreeWalker.ControlViewWalker.GetParent(element);
            if (parent == null || parent.Current.ControlType != ControlType.Group)
                throw new Exception("页面控件不支持导航。");
            element = parent;
        }
        object action;
        if (!element.TryGetCurrentPattern(InvokePattern.Pattern, out action))
            throw new Exception("页面控件不支持导航。");
        RequireForeground();
        ((InvokePattern)action).Invoke();
    }
    static bool Details() { return Has(Venue) && Has("场馆简介") && Has("预定"); }
    static bool Grid() { return Has("不可选") && Has("可预约") && Has("请先选择场次"); }
    static void Back()
    {
        var docs = Nodes("AppIndex").Where(e => e.Current.ControlType == ControlType.Document).ToList();
        if (docs.Count != 1) throw new Exception("无法识别小程序导航栏。");
        var back = TreeWalker.ControlViewWalker.GetFirstChild(docs[0]);
        if (back == null || back.Current.ControlType != ControlType.Group) throw new Exception("返回控件不可用。");
        Point pt = Center(back);
        var win = Bounds();
        if (pt.X < win.Left || pt.X > win.Left + (win.Right-win.Left)/8 || pt.Y < win.Top || pt.Y > win.Top + (win.Bottom-win.Top)/10)
            throw new Exception("无法确认返回按钮的位置。");
        Tap(back);
    }
    static void EnterDay(string date)
    {
        if (!Details())
        {
            if (!Grid()) throw new Exception("请停在「翔安校区羽毛球场」详情或未选择任何场次的余量页。");
            Back();
            Wait(Details, "返回后未能确认翔安场馆详情。");
        }
        if (!Has(date))
        {
            Back();
            Wait(() => Has(Venue) && !Has("场馆简介"), "无法返回场馆列表更新日期。");
            Tap(One(Venue));
            Wait(Details, "重新进入场馆失败。");
        }
        var day = One(date);
        var buttons = Nodes("预定").Where(e =>
            Math.Abs(Center(e).X - Center(day).X) < Math.Max(10, day.Current.BoundingRectangle.Width / 2)
            && Center(e).Y > Center(day).Y
            && Center(e).Y - Center(day).Y < day.Current.BoundingRectangle.Height * 4).ToList();
        if (buttons.Count != 1) throw new Exception("当天未开放或无法定位日期卡片。");
        Tap(buttons[0]);
        Wait(Grid, "日期卡片未打开场次表。");
        Wait(() => Has(date) && Has("01") && Has("10"), "场次表加载超时。");
    }

    static Bitmap Capture(Rect32 r)
    {
        var image = new Bitmap(r.Right - r.Left, r.Bottom - r.Top);
        using (var graphics = Graphics.FromImage(image))
        {
            var dc=graphics.GetHdc();
            bool captured;
            try { captured=PrintWindow(handle,dc,2); }
            finally { graphics.ReleaseHdc(dc); }
            if (captured) return image;
        }
        image.Dispose();
        throw new Exception("无法读取小程序窗口画面。");
    }
    static int Dist(Color a, Color b)
    {
        return Math.Max(Math.Abs(a.R-b.R), Math.Max(Math.Abs(a.G-b.G), Math.Abs(a.B-b.B)));
    }
    static bool Green(Color c) { return c.G > c.R + 10 && c.G >= c.B && c.B > c.R; }
    static Color Legend(Bitmap image, Rect32 win, string name, bool green)
    {
        var b = One(name).Current.BoundingRectangle;
        int y = (int)(b.Top+b.Height/2)-win.Top, left = (int)b.Left-win.Left;
        for (int x = left-2; x >= Math.Max(2, left-2*b.Height); x--)
        {
            var c = image.GetPixel(x,y);
            if ((green ? Green(c) && c.R > 140 : c.R > 130 && c.R < 240 && Dist(c,Color.FromArgb(c.R,c.R,c.R)) < 5)
                && Dist(c,image.GetPixel(x-2,y)) < 3 && Dist(c,image.GetPixel(x,y+2)) < 3) return c;
        }
        throw new Exception("无法识别图例：" + name + "。请放大并完整显示场次表。");
    }
    static bool Active(Bitmap image, Rect32 win, AutomationElement node)
    {
        var b = node.Current.BoundingRectangle;
        int count = 0;
        for (int y=(int)b.Top-win.Top; y<(int)b.Bottom-win.Top; y++)
            for (int x=(int)b.Left-win.Left; x<(int)b.Right-win.Left; x++)
            {
                Color c=image.GetPixel(x,y);
                if (Green(c) && c.R < 160) count++;
            }
        return count >= 4;
    }
    internal static bool Available(Bitmap image, int x, int y, int offset, Color free, Color full)
    {
        var samples=new[] {image.GetPixel(x-offset,y), image.GetPixel(x+offset,y),
                           image.GetPixel(x-offset,y+2), image.GetPixel(x+offset,y-2)};
        if (samples.All(c=>Dist(c,free)<=5)) return true;
        if (samples.All(c=>Dist(c,full)<=5)) return false;
        throw new Exception("场次颜色未知，请检查窗口大小、遮挡或页面变化。");
    }
    static List<object> Read(string date)
    {
        var win = Bounds();
        var cols = Enumerable.Range(1,10).Select(i => Center(One(i.ToString("00"))).X - win.Left).ToArray();
        int spacing = cols[1]-cols[0];
        if (spacing < 18 || cols.Skip(1).Where((x,i)=>Math.Abs(x-cols[i]-spacing)>2).Any())
            throw new Exception("场号列布局无法确认。");
        var slots = new List<object>();
        using (var image = Capture(win))
        {
            if (!Active(image,win,One(date))) throw new Exception("页面选中日期与请求日期不符。");
            Color free = Legend(image,win,"可预约",true), full = Legend(image,win,"不可选",false);
            for (int hour=10; hour<21; hour++)
            {
                string start = hour.ToString("00")+":00", end = (hour+1).ToString("00")+":00";
                var row = One(start+"-"+end);
                int y=Center(row).Y-win.Top;
                for (int i=0; i<cols.Length; i++)
                {
                    // Sample both sides of the glyph, away from text, borders and the lock icon.
                    int offset=Math.Max(5,spacing/3);
                    if (Available(image,cols[i],y,offset,free,full))
                        slots.Add(new {court=(i+1).ToString("00"), start=start, end=end});
                }
            }
        }
        return slots;
    }
    [STAThread] static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); }
            catch (EntryPointNotFoundException) { SetProcessDPIAware(); }
            DateTime target=DateTime.ParseExact(args[0],"yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture);
            string date=target.ToString("MM月dd日");
            Attach();
            EnterDay(date);
            Thread.Sleep(650);
            var win=Bounds();
            var day=One(date);
            using (var image=Capture(win))
                if (!Active(image,win,day)) { Tap(day); Thread.Sleep(750); }
            var first=Json.Serialize(Read(date));
            Thread.Sleep(350);
            var second=Read(date);
            if (first!=Json.Serialize(second)) throw new Exception("场次表正在变化，请在下一轮重读。");
            Console.WriteLine(Json.Serialize(new {date=args[0], slots=second}));
            return 0;
        }
        catch (Exception e)
        {
            // A closed or inaccessible window is an unknown reading, not a login prompt.
            try { if (LoginPageVisible()) { Console.Error.WriteLine("厦大体育需要重新登录"); return 2; } }
            catch (ElementNotAvailableException) { }
            catch (InvalidOperationException) { }
            catch (COMException) { }
            Console.Error.WriteLine(e.Message);
            return 1;
        }
    }
}
