using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("GUV Studio Setup")]
[assembly: AssemblyDescription("Offline installer for GUV Studio")]
[assembly: AssemblyProduct("GUV Studio")]
// AssemblyVersion comes from guvstudio.__version__ at build time.

internal static class Setup
{
    const string Product = "GUV Studio";
    const string ProgramName = "GUV Studio.exe";
    const string Marker = ".guv-studio-install";
    const string RegistryKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\GUVStudio";
    const string Magic = "GUVZIP01";
    static readonly Version ReleaseVersion = Assembly.GetExecutingAssembly().GetName().Version;
    static readonly string Self = Assembly.GetExecutingAssembly().Location;
    static readonly string InstallHome = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "GUVStudio");

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool MoveFileEx(string existing, string next, int flags);

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (Array.IndexOf(args, "--uninstall") >= 0 || Path.GetFileName(Self).Equals("Uninstall.exe",StringComparison.OrdinalIgnoreCase))
            return Remove();
        string target = Option(args, "--target");
        string report = Option(args, "--report");
        if (target != null && Array.IndexOf(args,"--quiet")>=0)
        {
            try {
                Install(target,false,false,null);
                if (report != null) File.WriteAllText(report,"OK",Encoding.UTF8);
                return 0;
            } catch (Exception e) {
                if (report != null) File.WriteAllText(report,e.ToString(),Encoding.UTF8);
                return 1;
            }
        }
        Application.Run(CreateWindow());
        return 0;
    }

    static string Option(string[] args,string option)
    {
        int index=Array.IndexOf(args,option);
        return index>=0 && index+1<args.Length ? args[index+1] : null;
    }

    static Form CreateWindow()
    {
        var view = new Form {
            Text="安装 GUV Studio", ClientSize=new Size(565,315),
            FormBorderStyle=FormBorderStyle.FixedDialog, MaximizeBox=false,
            StartPosition=FormStartPosition.CenterScreen, BackColor=Color.White,
            AutoScaleMode=AutoScaleMode.Dpi, Font=new Font("Microsoft YaHei UI",9F)
        };
        view.Icon=Icon.ExtractAssociatedIcon(Self);
        var hero = new Panel { Dock=DockStyle.Top, Height=93, BackColor=Color.FromArgb(17,45,52) };
        var name=new Label { Text=Product, ForeColor=Color.White,
            Font=new Font("Segoe UI",25F,FontStyle.Bold), Location=new Point(23,11), AutoSize=true };
        var strapline=new Label { Text="GUV 智能识别、追踪与荧光定量", ForeColor=Color.FromArgb(164,206,209),
            Location=new Point(28,61), AutoSize=true };
        hero.Controls.Add(name);
        hero.Controls.Add(strapline);
        view.Controls.Add(hero);
        view.Controls.Add(new Label {Text="安装到当前 Windows 用户，附带离线分析环境。",Location=new Point(26,112),AutoSize=true});
        view.Controls.Add(new Label {Text=InstallHome, Location=new Point(26,140),Size=new Size(511,26), ForeColor=Color.FromArgb(69,99,107), AutoEllipsis=true});
        var desktop=new CheckBox {Text="创建桌面快捷方式",Checked=true,Location=new Point(26,174),AutoSize=true};
        var launch=new CheckBox {Text="安装后打开 GUV Studio",Checked=true,Location=new Point(255,174),AutoSize=true};
        var progress=new ProgressBar {Location=new Point(26,214),Size=new Size(511,11),Minimum=0,Maximum=100};
        var status=new Label {Location=new Point(26,234),Size=new Size(493,22),Text="准备安装",ForeColor=Color.FromArgb(40,91,97)};
        var install=new Button { Text="安装",Location=new Point(426,268), Size=new Size(110,32), FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(0,108,114), ForeColor=Color.White };
        install.FlatAppearance.BorderSize=0;
        var close=new Button {Text="关闭",Location=new Point(309,268),Size=new Size(106,32)};
        bool running=false;
        close.Click += delegate { if (!running) view.Close(); };
        view.FormClosing += delegate(object sender, FormClosingEventArgs e) { if (running) e.Cancel=true; };
        install.Click += async delegate {
            install.Enabled=false;
            close.Enabled=false;
            running=true;
            var onProgress=new Progress<int>(value=>progress.Value=value);
            status.Text="正在安装程序与运行环境…";
            try {
                bool makeDesktop=desktop.Checked;
                await Task.Run(()=>Install(InstallHome,true,makeDesktop,onProgress));
                progress.Value=100;
                status.Text="安装完成";
                running=false;
                if (launch.Checked) Process.Start(Path.Combine(InstallHome,"app",ProgramName));
                view.Close();
            } catch(Exception e) {
                status.Text="安装失败";
                MessageBox.Show(view,e.Message,"GUV Studio",MessageBoxButtons.OK,MessageBoxIcon.Error);
                install.Enabled=true;
                close.Enabled=true;
            } finally { running=false; }
        };
        view.Controls.AddRange(new Control[]{desktop,launch,progress,status,install,close});
        view.AcceptButton=install;
        view.CancelButton=close;
        return view;
    }

    static long ReadTrailer(Stream f,out long length)
    {
        f.Seek(-16,SeekOrigin.End);
        var read=new BinaryReader(f,Encoding.ASCII,true);
        length=read.ReadInt64();
        var magic=Encoding.ASCII.GetString(read.ReadBytes(8));
        if (magic!=Magic || length<=0 || length>f.Length-16)
            throw new InvalidDataException("安装包不完整，请重新获取安装文件。");
        return f.Length-length-16;
    }

    static void CopyPortion(Stream source,Stream target,long bytes)
    {
        var buffer=new byte[1024*1024];
        while (bytes>0) {
            int count=source.Read(buffer,0,(int)Math.Min(bytes,buffer.Length));
            if (count==0) throw new EndOfStreamException();
            target.Write(buffer,0,count);
            bytes-=count;
        }
    }

    static void MoveInstallationDirectory(string from,string to)
    {
        for(int attempt=0;;attempt++) {
            try { Directory.Move(from,to); return; }
            catch(Exception e) {
                int code=e.HResult & 0xffff;
                if (!(e is IOException || e is UnauthorizedAccessException) ||
                    (code!=5 && code!=32 && code!=33) || attempt>=6 || Directory.Exists(to)) throw;
                System.Threading.Thread.Sleep(100 << attempt);
            }
        }
    }

    static void Install(string root,bool register,bool desktop,IProgress<int> progress)
    {
        root=Path.GetFullPath(root);
        Directory.CreateDirectory(root);
        string app=Path.Combine(root,"app");
        string marker=Path.Combine(root,Marker);
        if (Directory.Exists(app) && !File.Exists(marker))
            throw new IOException("目标位置已有同名 app 目录。");
        string token=Guid.NewGuid().ToString("N");
        string stage=Path.Combine(root,".guv-stage-"+token);
        string saved=Path.Combine(root,".guv-backup-"+token);
        string temp=Path.Combine(root,".guv-payload-"+token+".zip");
        Directory.CreateDirectory(stage);
        try {
            using (var exe=File.OpenRead(Self)) {
                long bytes;
                long prefix=ReadTrailer(exe,out bytes);
                exe.Position=prefix;
                using(var output=File.Create(temp)) CopyPortion(exe,output,bytes);
                if (progress!=null) progress.Report(9);
                using (var zip=ZipFile.OpenRead(temp)) {
                    int done=0;
                    string allowed=stage+Path.DirectorySeparatorChar;
                    foreach (var entry in zip.Entries) {
                        string target=Path.GetFullPath(Path.Combine(stage,entry.FullName));
                        if (!target.StartsWith(allowed,StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("安装包包含无效路径。");
                        if (entry.Name.Length==0) Directory.CreateDirectory(target);
                        else {
                            Directory.CreateDirectory(Path.GetDirectoryName(target));
                            entry.ExtractToFile(target);
                        }
                        done++;
                        if (progress!=null && done%12==0) progress.Report(9+84*done/zip.Entries.Count);
                    }
                }
                if (!File.Exists(Path.Combine(stage,ProgramName)))
                    throw new InvalidDataException("安装包缺少主程序。");
                if (Directory.Exists(app)) MoveInstallationDirectory(app,saved);
                try { MoveInstallationDirectory(stage,app); }
                catch {
                    if (Directory.Exists(saved) && !Directory.Exists(app)) MoveInstallationDirectory(saved,app);
                    throw;
                }
                File.WriteAllText(marker,"GUVStudio " + ReleaseVersion.ToString(3),Encoding.UTF8);
                if (register) {
                    string uninstaller=Path.Combine(root,"Uninstall.exe");
                    exe.Position=0;
                    using(var un=File.Create(uninstaller)) CopyPortion(exe,un,prefix);
                    Register(root,desktop);
                }
            }
        } finally {
            if (File.Exists(temp)) File.Delete(temp);
            DeleteTree(stage,root);
            if (Directory.Exists(app)) DeleteTree(saved,root);
        }
    }

    static void Shortcut(string path,string executable,string arguments)
    {
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link=shell.CreateShortcut(path);
        link.TargetPath=executable;
        link.Arguments=arguments;
        link.IconLocation=executable+",0";
        link.WorkingDirectory=Path.GetDirectoryName(executable);
        link.Save();
    }

    static void Register(string root,bool desktop)
    {
        string exe=Path.Combine(root,"app",ProgramName);
        string uninstall=Path.Combine(root,"Uninstall.exe");
        string programs=Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        string desktopDirectory=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        Shortcut(Path.Combine(programs,"GUV Studio.lnk"),exe,"");
        if (desktop) Shortcut(Path.Combine(desktopDirectory,"GUV Studio.lnk"),exe,"");
        using(var key=Registry.CurrentUser.CreateSubKey(RegistryKey)) {
            key.SetValue("DisplayName",Product);
            key.SetValue("DisplayVersion",ReleaseVersion.ToString(3));
            key.SetValue("InstallLocation",root);
            key.SetValue("DisplayIcon",exe);
            key.SetValue("UninstallString","\""+uninstall+"\" --uninstall");
            key.SetValue("NoModify",1,RegistryValueKind.DWord);
            key.SetValue("NoRepair",1,RegistryValueKind.DWord);
        }
    }

    static void DeleteTree(string path,string root)
    {
        path=Path.GetFullPath(path);
        if (Directory.Exists(path) && String.Equals(Path.GetDirectoryName(path),root,StringComparison.OrdinalIgnoreCase)
            && (File.GetAttributes(path)&FileAttributes.ReparsePoint)==0)
            Directory.Delete(path,true);
    }

    static int Remove()
    {
        string root=Path.GetDirectoryName(Self);
        if (!String.Equals(root,Path.GetFullPath(InstallHome),StringComparison.OrdinalIgnoreCase)
            || !File.Exists(Path.Combine(root,Marker))) {
            MessageBox.Show("未找到此用户的 GUV Studio 安装。","GUV Studio");
            return 1;
        }
        if (MessageBox.Show("卸载 GUV Studio？分析结果目录中的文件将保留。",Product,
                            MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes) return 0;
        try {
            DeleteTree(Path.Combine(root,"app"),root);
            foreach (var location in new [] { Environment.SpecialFolder.Programs, Environment.SpecialFolder.DesktopDirectory })
                File.Delete(Path.Combine(Environment.GetFolderPath(location),"GUV Studio.lnk"));
            Registry.CurrentUser.DeleteSubKeyTree(RegistryKey,false);
            File.Delete(Path.Combine(root,Marker));
            MoveFileEx(Self,null,4);
            MessageBox.Show("GUV Studio 已卸载。",Product);
            return 0;
        } catch(Exception e) {
            MessageBox.Show("请关闭 GUV Studio 后重试。\r\n"+e.Message,Product);
            return 1;
        }
    }
}
