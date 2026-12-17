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
        int parent=0;
        if (Array.IndexOf(args,"--update-from")>=0 &&
            (!int.TryParse(Option(args,"--update-from"),out parent) || parent<=0))
            return 2;
        if (target != null && Array.IndexOf(args,"--quiet")>=0)
        {
            try {
                if (String.Equals(Path.GetFullPath(target).TrimEnd(Path.DirectorySeparatorChar),InstallHome,
                                  StringComparison.OrdinalIgnoreCase))
                    throw new IOException("正式安装请使用图形界面。");
                WaitForExit(parent);
                Install(target,false,false,null,parent>0);
                if (report != null) File.WriteAllText(report,"OK",Encoding.UTF8);
                return 0;
            } catch (Exception e) {
                if (report != null) File.WriteAllText(report,e.ToString(),Encoding.UTF8);
                return 1;
            }
        }
        if (parent>0 && !String.Equals(Path.GetDirectoryName(Self),Path.Combine(InstallHome,"updates"),
                                      StringComparison.OrdinalIgnoreCase))
            return 2;
        Application.Run(CreateWindow(parent));
        return 0;
    }

    static string Option(string[] args,string option)
    {
        int index=Array.IndexOf(args,option);
        return index>=0 && index+1<args.Length ? args[index+1] : null;
    }

    static void WaitForExit(int pid)
    {
        if (pid<=0) return;
        try {
            using (Process parent=Process.GetProcessById(pid)) {
                if (!parent.WaitForExit(45000))
                    throw new IOException("原程序尚未退出，请保存复核并关闭 GUV Studio 后重试。");
            }
        } catch (ArgumentException) { /* The application has already exited. */ }
    }

    static void CheckRunning(string app)
    {
        string prefix=app+Path.DirectorySeparatorChar;
        foreach (string name in new string[]{"GUV Studio","GUV Agent"}) {
            foreach (Process process in Process.GetProcessesByName(name)) {
                using (process) {
                    string file=null;
                    try { file=process.MainModule.FileName; }
                    catch (InvalidOperationException) { continue; }
                    catch (System.ComponentModel.Win32Exception) { continue; }
                    if (file.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))
                        throw new IOException("还有 GUV Studio 或 GUV Agent 正在使用此版本。请等待任务完成，再关闭程序并重试。");
                }
            }
        }
    }

    static Form CreateWindow(int parent)
    {
        bool updating=parent>0;
        var view = new Form {
            Text="安装 GUV Studio", ClientSize=new Size(565,315),
            FormBorderStyle=FormBorderStyle.FixedDialog, MaximizeBox=false,
            StartPosition=FormStartPosition.CenterScreen, BackColor=Color.White,
            AutoScaleMode=AutoScaleMode.Dpi, Font=new Font("Microsoft YaHei UI",9F)
        };
        view.Text=(updating?"更新":"安装")+" GUV Studio "+ReleaseVersion.ToString(3);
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
        if (updating) {
            desktop.Checked=File.Exists(Path.Combine(Environment.GetFolderPath(
                Environment.SpecialFolder.DesktopDirectory),"GUV Studio.lnk"));
            install.Text="重试更新";
            launch.Text="完成后重新打开";
        }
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
                if (updating) {
                    status.Text="正在等待原程序退出…";
                    await Task.Run(()=>WaitForExit(parent));
                    status.Text="正在更新至 "+ReleaseVersion.ToString(3)+"…";
                }
                await Task.Run(()=>Install(InstallHome,true,makeDesktop,onProgress,updating));
                progress.Value=100;
                status.Text="安装完成";
                running=false;
                if (launch.Checked) {
                    try {
                        string app=Path.Combine(InstallHome,"app");
                        Process.Start(new ProcessStartInfo(Path.Combine(app,ProgramName)) { WorkingDirectory=app });
                    } catch(Exception e) {
                        MessageBox.Show(view,"安装完成。请从开始菜单打开 GUV Studio。\r\n"+e.Message,Product);
                    }
                }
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
        if (updating) view.Shown += delegate { install.PerformClick(); };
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

    static void Install(string root,bool register,bool desktop,IProgress<int> progress,bool updating)
    {
        root=Path.GetFullPath(root);
        if (root.Length<=Path.GetPathRoot(root).Length) throw new IOException("安装位置无效。");
        root=root.TrimEnd(Path.DirectorySeparatorChar);
        if (root.Length<3) throw new IOException("安装位置无效。");
        Directory.CreateDirectory(root);
        using (var guard=new FileStream(Path.Combine(root,".guv-installing"),FileMode.CreateNew,
                    FileAccess.ReadWrite,FileShare.None,8,FileOptions.DeleteOnClose)) {
            InstallLocked(root,register,desktop,progress,updating);
        }
    }

    static void InstallLocked(string root,bool register,bool desktop,IProgress<int> progress,bool updating)
    {
        root=Path.GetFullPath(root);
        Directory.CreateDirectory(root);
        string app=Path.Combine(root,"app");
        string marker=Path.Combine(root,Marker);
        if (Directory.Exists(app) && (!File.Exists(marker) ||
            (File.GetAttributes(app)&FileAttributes.ReparsePoint)!=0))
            throw new IOException("目标位置已有同名 app 目录。");
        if (File.Exists(marker)) {
            Version old;
            string info=File.ReadAllText(marker,Encoding.UTF8).Trim();
            if ((File.GetAttributes(marker)&FileAttributes.ReparsePoint)!=0 ||
                !info.StartsWith("GUVStudio ") || !Version.TryParse(info.Substring(10),out old))
                throw new IOException("安装标记异常，已保留原目录。");
            Version current=new Version(ReleaseVersion.ToString(3));
            if (old>current || (updating && old>=current))
                throw new IOException("本机已有相同或更新的版本，已停止更新。");
        } else if (updating) {
            throw new IOException("未找到已安装的 GUV Studio，请从版本页手动下载安装。");
        }
        if (updating && !File.Exists(Path.Combine(app,ProgramName)))
            throw new IOException("原程序不完整，请重新安装。");
        CheckRunning(app);
        string token=Guid.NewGuid().ToString("N");
        string stage=Path.Combine(root,".guv-stage-"+token);
        string saved=Path.Combine(root,".guv-backup-"+token);
        string temp=Path.Combine(root,".guv-payload-"+token+".zip");
        string uninstaller=Path.Combine(root,"Uninstall.exe");
        string oldUn=Path.Combine(root,".guv-uninstall-"+token+".bak");
        string newUn=Path.Combine(root,".guv-uninstall-"+token+".new");
        string oldMarker=Path.Combine(root,".guv-marker-"+token+".bak");
        string newMarker=Path.Combine(root,".guv-marker-"+token+".new");
        bool committed=false,changedMarker=false,changedUn=false;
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
                File.WriteAllText(newMarker,"GUVStudio " + ReleaseVersion.ToString(3),Encoding.UTF8);
                if (register) {
                    exe.Position=0;
                    using(var un=File.Create(newUn)) CopyPortion(exe,un,prefix);
                }
                CheckRunning(app);
                if (Directory.Exists(app)) MoveInstallationDirectory(app,saved);
                try {
                    MoveInstallationDirectory(stage,app);
                    if (File.Exists(marker)) File.Replace(newMarker,marker,oldMarker);
                    else File.Move(newMarker,marker);
                    changedMarker=true;
                    if (register) {
                        if (File.Exists(uninstaller)) File.Replace(newUn,uninstaller,oldUn);
                        else File.Move(newUn,uninstaller);
                        changedUn=true;
                        Register(root,desktop);
                    }
                    committed=true;
                } catch {
                    // Never discard the backup if a move or registration fails.
                    if (Directory.Exists(app)) MoveInstallationDirectory(app,stage);
                    if (Directory.Exists(saved)) MoveInstallationDirectory(saved,app);
                    if (changedMarker) RestoreFile(oldMarker,marker);
                    if (changedUn) RestoreFile(oldUn,uninstaller);
                    throw;
                }
            }
        } finally {
            TryCleanup(temp,root);
            TryCleanup(stage,root);
            TryCleanup(newMarker,root);
            TryCleanup(newUn,root);
            if (committed) {
                TryCleanup(saved,root);
                TryCleanup(oldMarker,root);
                TryCleanup(oldUn,root);
            }
        }
    }

    static void RestoreFile(string backup,string target)
    {
        if (File.Exists(backup)) File.Replace(backup,target,null);
        else File.Delete(target);
    }

    static void TryCleanup(string path,string root)
    {
        try {
            if (Directory.Exists(path)) DeleteTree(path,root);
            else if (File.Exists(path)) File.Delete(path);
        } catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    static void Shortcut(string path,string executable,string arguments)
    {
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link=shell.CreateShortcut(path);
        link.TargetPath=executable;
        link.Arguments=arguments;
        link.IconLocation=(executable.EndsWith(".html",StringComparison.OrdinalIgnoreCase)
            ? Path.Combine(Path.GetDirectoryName(executable),ProgramName) : executable)+",0";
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
        Shortcut(Path.Combine(programs,"GUV Studio 使用说明.lnk"),Path.Combine(root,"app","使用说明.html"),"");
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
            File.Delete(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"GUV Studio 使用说明.lnk"));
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
