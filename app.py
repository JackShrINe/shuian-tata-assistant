import desktop_ui as ui
import sys
import copy
import ctypes
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from PIL import ImageTk
import engine
import hunt
from pathlib import Path
from package_check import VERSION
from audio_alert import AudioPlayer,DEFAULT_LABEL,FORMATS
import fishing_adb
import activity_transport
from adb_backend import AdbClient,Session,AdbError,find_adb,DEFAULT_POINTS

FISH_MODES = {
    '普通 ADB 后台': 'adb',
    '前台取图 + ADB 点击': 'desktop',
    '后台视频流 + 长连接触摸': 'stream',
}
FISH_LATENCY_DEFAULTS = {'adb': 150, 'desktop': 100, 'stream': 35}
ACTIVITY_MODES = {label: mode for label, mode in FISH_MODES.items() if mode != 'desktop'}
WECHAT_MODE='微信窗口' if ui.MAC else '微信窗口后台'

POINT_LABELS={'开始探险':'home','准备前进':'forward','宝藏展示继续':'treasure','增益收下':'buff','结算收下':'result','撤离':'retreat','战斗':'fight','打开图鉴':'catalog','未知画面尝试继续':'unknown'}
POINT_LABELS.update({'钓鱼：下钩/拉钩/黄条/收下':'fish_action','围猎：开始':'hunt_start','围猎：锁定':'hunt_lock','围猎：狂暴':'hunt_rage','围猎：退出':'hunt_exit'})

class App(engine.Runner):
    wechat=False
    window_target=None
    def __init__(self,root):
        self.root=root;root.title('水岸塔塔游戏助手  '+VERSION);ui.setup(root,self.wechat)
        self.q=queue.Queue();self.stop=threading.Event();self.worker=None;self.closed=threading.Event()
        root.bind('<F1>',lambda event:self.about())
        if ui.MAC:
            root.bind_all('<Command-period>',lambda event:self.request_stop())
            root.bind_all('<F9>',lambda event:self.request_stop())
            root.createcommand('tk::mac::Quit',self.close)
        self.settings=engine.load(engine.CONFIG,{})
        self.audio_player=AudioPlayer()
        self.hunt_audio_path=self.settings.get('hunt_audio_path','')
        self.profiles=self.settings.get('profiles',{})
        self.catalog=engine.fill_catalog_slots(engine.load(engine.CATALOG,engine.INITIAL_CATALOG.copy()))
        self.adb=tk.StringVar(value=self.settings.get('adb_path') or ('' if self.wechat else find_adb()))
        self.serial=tk.StringVar(value=self.settings.get('serial',''))
        self.address=tk.StringVar(value='127.0.0.1:16384')
        self.normal=tk.StringVar(value=str(self.settings.get('normal',20)))
        self.protected=tk.StringVar(value=str(self.settings.get('protected',60)))
        self.continuous=tk.BooleanVar(value=self.settings.get('continuous',False));self.observe=tk.BooleanVar(value=True)
        self.status=tk.StringVar(value='请先绑定游戏')
        self.binding=tk.StringVar(value='未连接或绑定。')
        panel=ttk.Frame(root,padding=(10,7));panel.pack(fill='x')
        ttk.Label(panel,text='ADB 路径：').grid(row=0,column=0,sticky='w')
        ttk.Entry(panel,textvariable=self.adb,width=73).grid(row=0,column=1,columnspan=4,sticky='ew')
        ttk.Button(panel,text='选择 adb.exe',command=self.browse_adb).grid(row=0,column=5,padx=4)
        ttk.Label(panel,text='设备：').grid(row=1,column=0,sticky='w',pady=7)
        self.device_box=ttk.Combobox(panel,textvariable=self.serial,width=28,state='readonly');self.device_box.grid(row=1,column=1,sticky='w')
        self.device_box.bind('<<ComboboxSelected>>',self.device_changed)
        ttk.Button(panel,text='刷新设备',command=self.refresh).grid(row=1,column=2,padx=4)
        ttk.Entry(panel,textvariable=self.address,width=23).grid(row=1,column=3)
        ttk.Button(panel,text='连接此端口',command=self.connect).grid(row=1,column=4,padx=4)
        ttk.Button(panel,text='绑定当前游戏',command=self.bind_game).grid(row=1,column=5)
        if self.wechat:
            for widget in panel.grid_slaves():widget.grid_remove()
            self.serial.set('wechat')
            ttk.Button(panel,text='绑定微信',style='Go.TButton',command=self.bind_wechat).pack(side='left')
            ttk.Button(panel,text='停止  ⌃⌥⌘' if ui.MAC else '停止  F9',command=self.request_stop,style='Stop.TButton').pack(side='right')
        row=panel if self.wechat else ttk.Frame(root,padding=(10,7))
        if not self.wechat:row.pack(fill='x')
        for title,mode in [('预览画面','preview'),('校准区域','region'),('校准点击','points')]:
            ttk.Button(row,text=title,command=lambda mode=mode:self.calibrate(mode)).pack(side='left',padx=(6,0))
        if self.wechat:
            ttk.Button(panel,text='关于',command=self.about,padding=(5,3)).pack(side='right',padx=5)
        binding=ttk.Label(root,textvariable=self.binding,padding=(12,0,8,6),foreground=ui.MUTED)
        binding.pack(fill='x')
        binding.bind('<Configure>',lambda e:binding.configure(wraplength=max(100,e.width-24)))
        connection_row=ttk.Frame(root,padding=(10,0,10,5));connection_row.pack(fill='x')
        self.stream_server=tk.StringVar(value=self.settings.get('scrcpy_server',self.settings.get('fish_scrcpy_server','')))
        saved_activity_mode=self.settings.get('activity_mode','stream')
        self.activity_mode=tk.StringVar(value=next((label for label,mode in ACTIVITY_MODES.items() if mode==saved_activity_mode),'后台视频流 + 长连接触摸'))
        ttk.Label(connection_row,text='遗迹和围猎连接方式').pack(side='left',padx=(0,6))
        mode_choice=ttk.Combobox(connection_row,textvariable=self.activity_mode,values=tuple(ACTIVITY_MODES),state='readonly',width=30)
        mode_choice.pack(side='left')
        mode_choice.bind('<<ComboboxSelected>>',self.save_activity_mode)
        ttk.Button(connection_row,text='选择 scrcpy 服务文件',command=self.select_stream_server).pack(side='left',padx=6)
        self.server_name=tk.StringVar(value=Path(self.stream_server.get()).name or '尚未选择服务文件')
        ttk.Label(connection_row,textvariable=self.server_name).pack(side='left')
        if self.wechat:connection_row.pack_forget()
        self.activity_log=ui.ActivityLog(root,self.status)
        self.logs=self.activity_log.text
        self.tabs=ui.Pages(root)
        self.tabs.pack(fill='both',expand=True,padx=10,pady=8)
        relic=self.tabs.page('遗迹探险')
        hunt_page=self.tabs.page('围猎萨满' if self.wechat else '围猎萨满（半自动建议）')
        self.fish_page=self.tabs.page('钓鱼助手')
        saved_mode=self.settings.get('fish_mode','stream')
        self.fish_mode=tk.StringVar(value=next((label for label,mode in FISH_MODES.items() if mode==saved_mode),next(iter(FISH_MODES))))
        mode_row=ttk.Frame(self.fish_page);mode_row.pack(fill='x',padx=10,pady=6)
        ttk.Label(mode_row,text='取图和点击方式').pack(side='left',padx=(0,6))
        fish_mode_choice=ttk.Combobox(mode_row,textvariable=self.fish_mode,values=tuple(FISH_MODES),state='readonly',width=30)
        fish_mode_choice.pack(side='left')
        fish_mode_choice.bind('<<ComboboxSelected>>',self.change_fish_mode)
        ttk.Button(mode_row,text='框选前台画面（3 秒后）',command=self.calibrate_fish_desktop).pack(side='left',padx=8)
        if self.wechat:
            mode_row.pack_forget()
            self.fish_mode.set(WECHAT_MODE)
        self.fish_observe=tk.BooleanVar(value=True)
        self.fish_space=tk.BooleanVar(value=sys.platform=='win32' and self.settings.get('fish_space',True))
        self.fish_continuous=tk.BooleanVar(value=self.settings.get('fish_continuous',True))
        self.fish_timing=tk.BooleanVar(value=self.settings.get('fish_auto_timing',True))
        self.fish_casts=tk.StringVar(value=str(self.settings.get('fish_max_casts',20)))
        self.fish_minutes=tk.StringVar(value=str(self.settings.get('fish_max_minutes',15)))
        self.fish_latencies=dict(FISH_LATENCY_DEFAULTS,adb=self.settings.get('fish_input_latency',150))
        self.fish_latencies.update(self.settings.get('fish_latencies',{}))
        self.fish_latency_mode=FISH_MODES[self.fish_mode.get()]
        self.fish_latency=tk.StringVar(value=str(self.fish_latencies[self.fish_latency_mode]))
        options_fish=ttk.Frame(self.fish_page);options_fish.pack(fill='x',padx=10,pady=6)
        ttk.Checkbutton(options_fish,text='仅观察，不操作',variable=self.fish_observe).pack(side='left')
        ttk.Checkbutton(options_fish,text='连续钓鱼',variable=self.fish_continuous).pack(side='left',padx=12)
        ttk.Checkbutton(options_fish,text='自动判断黄条',variable=self.fish_timing).pack(side='left',padx=12)
        if self.wechat and sys.platform=='win32':
            ttk.Checkbutton(options_fish,text='前台空格',variable=self.fish_space).pack(side='left',padx=6)
        limits_fish=ttk.Frame(self.fish_page);limits_fish.pack(fill='x',padx=10,pady=6)
        for label,value in (('下钩上限',self.fish_casts),('时间上限（分钟）',self.fish_minutes),('延迟补偿（毫秒）',self.fish_latency)):
            ttk.Label(limits_fish,text=label).pack(side='left',padx=5)
            ttk.Entry(limits_fish,textvariable=value,width=6).pack(side='left')
        buttons_fish=ttk.Frame(self.fish_page);buttons_fish.pack(fill='x',padx=10,pady=10)
        ttk.Button(buttons_fish,text='启动钓鱼（3 秒后）',style='Go.TButton',command=self.start_fishing).pack(side='left',padx=3)
        if not self.wechat:ttk.Button(buttons_fish,text='校准钓鱼按钮',command=lambda:self.calibrate('points')).pack(side='left',padx=3)
        if not self.wechat:ttk.Button(buttons_fish,text='停止 F9',style='Stop.TButton',command=self.request_stop).pack(side='left',padx=3)
        note='首次使用请先校准钓鱼按钮。'
        if self.wechat:
            note='进入钓鱼页面后启动，自动定位游戏区域。'+('请保持游戏在前台。' if ui.MAC else '使用空格时请切回游戏并保持前台，取消勾选可改用后台点击。')
        ttk.Label(self.fish_page,text=note+'连续钓鱼时不限制次数和时间。',
                  padding=10,foreground=ui.MUTED,wraplength=610).pack(anchor='w')
        if self.wechat:
            from treasure_tab import TreasureTab
            self.treasure=TreasureTab(self)
            self.add_wechat_tab('gold','夺金总攻助战','打开失落的黄金城地图后启动，自动申请加入画面中的总攻。')
            self.add_wechat_tab('main','推主线','从主线地图或上阵页启动，请先上满 15 人。')
        self.hunt_observe=tk.BooleanVar(value=True);self.hunt_rage=tk.BooleanVar(value=self.wechat)
        self.hunt_timeout=tk.StringVar(value='15');self.hunt_events=tk.BooleanVar(value=False)
        self.hunt_auto_next=tk.BooleanVar(value=False if self.wechat else self.settings.get('hunt_auto_next',True))
        self.hunt_sound=tk.BooleanVar(value=self.settings.get('hunt_sound',False))
        self.hunt_pause_low=tk.BooleanVar(value=self.settings.get('hunt_pause_low_stock',True))
        self.hunt_pause_unknown=tk.BooleanVar(value=self.settings.get('hunt_pause_repeated_unknown',False))
        ttk.Label(hunt_page,text='200 倍场 · 萨满出现后自动锁定',font=ui.BOLD,foreground=ui.ACCENT,padding=(12,8)).pack(anchor='w')
        hunt_options=ttk.Frame(hunt_page);hunt_options.pack(fill='x',padx=10,pady=5)
        ttk.Checkbutton(hunt_options,text='仅观察，不点击',variable=self.hunt_observe).pack(side='left')
        ttk.Checkbutton(hunt_options,text='锁定后开狂暴' if self.wechat else '锁定后开启狂暴（默认关）',variable=self.hunt_rage).pack(side='left',padx=15)
        ttk.Label(hunt_options,text='攻击时限（秒）').pack(side='left')
        ttk.Entry(hunt_options,textvariable=self.hunt_timeout,width=5).pack(side='left')
        ttk.Checkbutton(hunt_page,text='仅观察：持续测试萨满出现与死亡线索（不点击，优先于自动模式）',variable=self.hunt_events).pack(anchor='w',padx=10,pady=4)
        hunt_cycle=ttk.Frame(hunt_page);hunt_cycle.pack(fill='x',padx=10,pady=4)
        ttk.Checkbutton(hunt_cycle,text='自动下一轮',variable=self.hunt_auto_next).pack(side='left')
        ttk.Checkbutton(hunt_cycle,text='萨满出现时提醒',variable=self.hunt_sound).pack(side='left',padx=15)
        ttk.Button(hunt_cycle,text='试听',command=self.play_hunt_alert).pack(side='left')
        audio_row=ttk.Frame(hunt_page);audio_row.pack(fill='x',padx=10,pady=4)
        self.audio_label=tk.StringVar(value=Path(self.hunt_audio_path).name if self.hunt_audio_path else DEFAULT_LABEL)
        ttk.Button(audio_row,text='选择提示音',command=self.select_hunt_audio).pack(side='left')
        ttk.Button(audio_row,text='恢复默认',command=self.reset_hunt_audio).pack(side='left',padx=5)
        ttk.Label(audio_row,textvariable=self.audio_label,wraplength=570).pack(side='left',padx=5)
        if not self.wechat:ttk.Checkbutton(hunt_page,text='锁定不足3个自动暂停（关闭时跳过数量检查）',variable=self.hunt_pause_low).pack(anchor='w',padx=10,pady=4)
        hunt_buttons=ttk.Frame(hunt_page);hunt_buttons.pack(fill='x',padx=10,pady=4)
        ttk.Button(hunt_buttons,text='启动围猎（3 秒后）',style='Go.TButton',command=self.start_hunt).pack(side='left',padx=3)
        if self.wechat:
            mode_hint=ttk.Label(hunt_buttons)
            mode_hint.pack(side='left')
            def refresh_hint(*args):
                observe=self.hunt_observe.get()
                mode_hint.configure(text='仅观察   ·   不消耗道具' if observe else ('自动连续围猎' if self.hunt_auto_next.get() else '自动围猎一轮')+'   ·   消耗道具和金猎币',
                                    foreground=ui.ACCENT if observe else '#ac510a')
            for flag in (self.hunt_observe,self.hunt_auto_next):flag.trace_add('write',refresh_hint)
            refresh_hint()
        ttk.Button(hunt_buttons,text='校准识别区域',command=lambda:self.calibrate('hunt_regions')).pack(side='left',padx=3)
        ttk.Button(hunt_buttons,text='校准点击位置',command=lambda:self.calibrate('points')).pack(side='left',padx=3)
        ttk.Button(hunt_buttons,text='停止 F9',style='Stop.TButton',command=self.request_stop).pack(side='left',padx=3)
        ttk.Checkbutton(hunt_page,text='2分钟内3次未知退出后暂停（默认关）',variable=self.hunt_pause_unknown).pack(anchor='w',padx=10,pady=4)
        text='建议开启声音提醒，手动确认击杀并退场。F9 只停止助手，游戏可能继续射击。'
        if self.wechat:
            self.hunt_page=hunt_page
            for widget in hunt_page.winfo_children():
                if isinstance(widget,ttk.Checkbutton) and str(widget.cget('variable')) in (str(self.hunt_events),str(self.hunt_pause_unknown)):
                    widget.pack_forget()
            hunt_buttons.pack_configure(before=hunt_cycle)
            for widget in hunt_buttons.winfo_children():
                if '校准' in widget.cget('text') or '停止' in widget.cget('text'):widget.pack_forget()
            text='请留意道具余量。助手停止后游戏可能继续射击，请确认已退场。'
        ttk.Label(hunt_page,text=text,padding=(12,6),foreground=ui.MUTED,justify='left',wraplength=880).pack(anchor='w')
        options=ttk.Frame(relic,padding=(10,3));options.pack(fill='x')
        ttk.Label(options,text='普通撤离 ≤').pack(side='left');ttk.Entry(options,textvariable=self.normal,width=5).pack(side='left')
        ttk.Label(options,text='%    保纪录撤离 ≤').pack(side='left');ttk.Entry(options,textvariable=self.protected,width=5).pack(side='left')
        ttk.Label(options,text='%').pack(side='left')
        ttk.Checkbutton(options,text='结算后继续下一局',variable=self.continuous).pack(side='left',padx=12)
        ttk.Checkbutton(options,text='仅观察，不点击',variable=self.observe).pack(side='left',padx=8)
        buttons=ttk.Frame(relic,padding=(10,5));buttons.pack(fill='x')
        for text,fn in [('打开游戏图鉴',self.open_catalog),('扫描图鉴',self.scan),('保存图鉴',self.save_catalog),('恢复图鉴',self.restore_catalog),('导入图鉴',self.import_catalog),('启动（3 秒后）',self.start),('停止 F9',self.request_stop)]:
            if self.wechat and text.startswith('停止'):continue
            ttk.Button(buttons,text=text,style='Go.TButton' if text.startswith('启动') else 'Stop.TButton' if text.startswith('停止') else 'TButton',command=fn).pack(side='left',padx=2)
        ttk.Label(relic,text='扫描会覆盖原分数，探险中只保存更高分。',padding=(10,0)).pack(anchor='w')
        self.editor=tk.Text(relic,width=1,height=10,font=ui.FONT,undo=True,background=ui.WHITE,foreground=ui.INK,insertbackground=ui.INK)
        self.editor.pack(fill='both',expand=True,padx=10,pady=5)
        self.set_editor(self.catalog)
        root.after(100,self.pump);root.protocol('WM_DELETE_WINDOW',self.close)
        if '--check-package' not in sys.argv:
            threading.Thread(target=self.hotkey,daemon=True).start()
        if self.serial.get():self.device_box['values']=[self.serial.get()]
        self.update_binding()

    def about(self):
        win=tk.Toplevel(self.root)
        win.title('关于')
        win.transient(self.root)
        win.resizable(False,False)
        panel=ttk.Frame(win,padding=20)
        panel.pack()
        ttk.Label(panel,text='水岸塔塔游戏助手  '+VERSION,font=(ui.FONT[0],15,'bold')).pack(anchor='w')
        ttk.Label(panel,text='已内置离线文字识别。仅供个人学习与非商业交流。',padding=(0,8)).pack(anchor='w')
        ttk.Label(panel,text='钓鱼与主线　zz11-m 及贡献者（GPL-3.0）\n夺金识别　　改自 bojack-MA/tata-assistant',foreground=ui.MUTED).pack(anchor='w')
        row=ttk.Frame(panel,padding=(0,14,0,0))
        row.pack(fill='x')
        def export():
            import zipfile,shutil
            path=filedialog.asksaveasfilename(parent=win,initialfile='水岸塔塔游戏助手-源码与许可.zip',defaultextension='.zip',filetypes=[('ZIP','*.zip')])
            if not path:return
            try:
                shutil.copyfile(engine.ROOT/'sources.zip',path)
                with zipfile.ZipFile(path,'a') as z:
                    for key in (engine.ROOT/'resources.txt').read_text(encoding='utf-8').splitlines():
                        z.write(engine.ROOT/key,key)
            except OSError as e:messagebox.showerror('保存失败',str(e),parent=win)
            else:messagebox.showinfo('已保存','源码与许可已导出。',parent=win)
        if getattr(sys,'frozen',False) or (ui.MAC and (engine.ROOT/'sources.zip').is_file()):
            ttk.Button(row,text='导出源码与许可',command=export).pack(side='left')
        ttk.Button(row,text='关闭',command=win.destroy).pack(side='right')
        win.bind('<Escape>',lambda e:win.destroy())

    def busy(self):return self.worker is not None and self.worker.is_alive()

    def change_fish_mode(self,event=None):
        self.fish_latencies[self.fish_latency_mode]=self.fish_latency.get()
        self.fish_latency_mode=FISH_MODES[self.fish_mode.get()]
        self.fish_latency.set(str(self.fish_latencies[self.fish_latency_mode]))

    def save_activity_mode(self,event=None):
        self.settings['activity_mode']=ACTIVITY_MODES[self.activity_mode.get()]
        self.save_settings()

    def select_stream_server(self):
        if not self.idle():return
        path=filedialog.askopenfilename(title='选择官方 scrcpy 3.3.4 中的 scrcpy-server')
        if path:
            self.stream_server.set(path)
            self.server_name.set(Path(path).name)
            self.settings['scrcpy_server']=path
            self.save_settings()
            self.status.set('已选择服务文件：'+Path(path).name)

    def calibrate_fish_desktop(self):
        if not self.idle():return
        try:session=self.get_session()
        except Exception as error:messagebox.showerror('无法框选',str(error));return
        def work():
            import mss
            from PIL import Image
            user=ctypes.windll.user32
            user.GetForegroundWindow.restype=ctypes.wintypes.HWND
            hwnd=user.GetForegroundWindow()
            name=activity_transport.window_name(hwnd)
            if not name[1] or name[1]==self.window_title:
                raise AdbError('请在倒计时内点击 MuMu 窗口，再框选游戏画面。')
            with mss.MSS() as screen:
                monitor=screen.monitors[0]
                shot=screen.grab(monitor)
                image=Image.frombytes('RGB',shot.size,shot.rgb)
            profile=copy.deepcopy(session.profile)
            profile['_desktop_snapshot']=(monitor['left'],monitor['top'],name,activity_transport.window_bounds(hwnd))
            self.q.put(('calibration',('desktop',image,session.client.serial,profile)))
        self.window_title=self.root.title()
        self.begin('3秒后截取 Windows 桌面，请显示并点击 MuMu',work,delay=3)

    def start_fishing(self):
        if not self.idle():return
        try:
            casts=int(self.fish_casts.get());minutes=float(self.fish_minutes.get());latency=float(self.fish_latency.get())
            if not 1<=casts<=10000 or not 1<=minutes<=1440 or not 0<=latency<=250:
                raise ValueError('下钩上限1—10000、分钟上限1—1440、输入补偿0—250毫秒。')
            session=self.get_session();fishing_adb.components()
            mode=FISH_MODES[self.fish_mode.get()]
            calibration=session.profile.get('fish_desktop')
            if mode=='desktop':
                if not calibration:raise ValueError('请先点击“框选前台画面”。')
                import mss
        except ImportError as error:
            messagebox.showerror('缺少钓鱼依赖',f'请更新 requirements.txt 中的依赖。{error}');return
        except Exception as error:messagebox.showerror('无法启动钓鱼',str(error));return
        observe=self.fish_observe.get();continuous=self.fish_continuous.get();timing=self.fish_timing.get()
        space=mode=='wechat' and self.fish_space.get()
        if mode=='wechat':self.settings['fish_space']=space
        self.fish_latencies[mode]=latency
        self.settings.update({'fish_max_casts':casts,'fish_max_minutes':minutes,'fish_latencies':self.fish_latencies,
                              'fish_continuous':continuous,'fish_auto_timing':timing,'fish_mode':mode});self.save_settings()
        def run_with(source,interval):
            if mode=='wechat':source=fishing_adb.WeChatFishing(source,space and not observe)
            fishing_adb.run(source,self.stop,lambda key,value:self.q.put((key,value)),
                            observe,continuous,casts,minutes,timing,latency,interval=interval)
        interval={'adb':.1,'desktop':1/60,'stream':0,'wechat':1/60}[mode]
        self.run_activity('钓鱼助手',lambda source:run_with(source,interval),session=session,
                          observe=observe,mode=mode,calibration=calibration,max_size=960,delay=3,requires_region=False)
    def idle(self):
        if self.busy():messagebox.showinfo('任务运行中','请先停止当前任务，结束后再修改连接或校准。');return False
        return True
    def get_client(self):return AdbClient(self.adb.get().strip(),self.serial.get().strip())
    def add_wechat_tab(self,mode,title,note):
        page=self.tabs.page(title,padding=12)
        observe=tk.BooleanVar(value=True)
        duration=tk.StringVar(value='30')
        ttk.Label(page,text=note,wraplength=800).pack(anchor='w',pady=2)
        controls=ttk.Frame(page)
        controls.pack(anchor='w',pady=5)
        ttk.Checkbutton(controls,text='仅观察，不点击',variable=observe).pack(side='left')
        ttk.Label(controls,text='时长（分钟）').pack(side='left',padx=8)
        ttk.Entry(controls,width=6,textvariable=duration).pack(side='left')
        change=tk.BooleanVar(value=False)
        if mode=='main':
            from wechat_lineups import RackCache,manual_scan
            self.rack_cache=RackCache()
            row=ttk.Frame(page)
            row.pack(fill='x')
            ttk.Checkbutton(row,text='战败后自动换阵',variable=change).pack(side='left')
            def refresh_rack():
                self.run_activity('扫描角色栏',lambda src:manual_scan(src,self.stop,emit,self.rack_cache),
                                  observe=False)
            ttk.Button(row,text='重新扫描角色栏',command=refresh_rack).pack(side='left',padx=8)
            ttk.Label(row,text='仅滑动，不换阵',foreground=ui.MUTED).pack(side='left')
            ttk.Label(page,text='首次自动换阵前扫描一次。请在上阵页选择「全部」。').pack(anchor='w')
            self.lineup_panel(page)
            self.main_controls=(page,observe,duration,change)
        def emit(text):
            for key in ('log','status'):self.q.put((key,title+' · '+text))
        def start_task():
            from wechat_tasks import run
            try:
                minutes=int(duration.get())
                if not 1<=minutes<=1440:raise ValueError
            except ValueError:
                messagebox.showerror('时长无效','请输入 1 到 1440 之间的整数分钟数。')
                return
            switch=change.get()
            self.run_activity(title,lambda src:run(src,self.stop,emit,mode,minutes,switch,
                              self.rack_cache if switch else None,
                              on_stage=self.report_stage if mode=='main' else None),
                              observe=observe.get(),delay=3)
        ttk.Button(controls,text='启动（3 秒后）',style='Go.TButton',command=start_task).pack(side='left',padx=12)

    def lineup_panel(self,page):
        from wechat_lineups import guides,source_name,lookup
        bar=ttk.Frame(page)
        bar.pack(anchor='w',pady=6)
        stage=tk.StringVar()
        ttk.Entry(bar,textvariable=stage,width=10).pack(side='left')
        state={'items':[],'stage':''}
        choice=ttk.Combobox(bar,state='readonly',width=32)
        grid=ttk.Frame(page)
        grid.pack(fill='x')
        for col in range(5):grid.columnconfigure(col,weight=1,uniform='board')
        cells=[]
        for i in range(25):
            label=ttk.Label(grid,anchor='center',width=1,background='#edf5f6',padding=2)
            label.grid(row=i//5,column=i%5,sticky="ew",padx=1,pady=1)
            cells.append(label)
        def show(event=None):
            idx=choice.current()
            board=state['items'][idx].board if idx>=0 else [None]*25
            for label,unit in zip(cells,board):
                label.configure(text=unit.name if unit else '·',foreground='#104b73' if unit else '#999999')
        def search():
            try:
                chapter,level=map(int,stage.get().strip().split('-'))
                if not (1<=chapter<=999 and 1<=level<=999):raise ValueError
            except ValueError:
                messagebox.showerror('关卡格式','请输入章号-关号，例如 37-10');return
            state['items']=items=guides((chapter,level))
            state['stage']=f'{chapter}-{level}'
            choice.set('')
            choice['values']=[f'{chapter}-{level} · {i}/{len(items)} · '+(
                '14 人攻略 + 自动补位' if len(g.units)==14 else source_name(g.url)+' · 15人')
                for i,g in enumerate(items,1)]
            if items:choice.current(0)
            else:choice.set('本关没有收录阵容')
            show()
        def sync(value):
            if not value:
                stage.set('')
                state.update(items=[],stage='')
                choice['values']=()
                choice.set('上阵后自动识别关卡，也可手动查询')
                show()
            elif value!=state['stage'] or stage.get()!=value:
                stage.set(value)
                search()
                self.activity_log.append(f'推主线 · 识别到 {value}，共 {len(state["items"])} 套方案')
        self.sync_stage=sync
        def detect():
            if not self.idle():return
            try:
                session=self.get_session()
                if not session.profile.get('region'):raise ValueError('请先校准区域')
            except Exception as exc:messagebox.showerror('读取关卡',str(exc));return
            def read():
                chapter,level=lookup(session)
                self.q.put(('stage_lookup',f'{chapter}-{level}'))
            self.begin('读取关卡',read)
        def accept(value):
            stage.set(value)
            search()
            self.status.set(f'识别到 {value}，共 {len(state["items"])} 套方案。预览不会操作游戏。')
        self.accept_stage=accept
        ttk.Button(bar,text='查询阵容',command=search).pack(side='left',padx=5)
        ttk.Button(bar,text='读取关卡',command=detect).pack(side='left',padx=5)
        choice.pack(side='left')
        choice.bind('<<ComboboxSelected>>',show)
        ttk.Label(page,text='敌方在上。自动换阵优先用塔塔鱼，切换预览不影响顺序。').pack(anchor='w')
        sync(None)

    def report_stage(self,stage):
        self.q.put(('live_stage',f'{stage[0]}-{stage[1]}'))

    def bind_wechat(self):
        if not self.idle():return
        from wechat_backend import find,WeChatSession,update_region
        old=copy.deepcopy(self.profiles.get('wechat',{}))
        main_selected=self.tabs.select()==str(self.tabs.tab_frame(self.main_controls[0]))
        def work():
            target=find()
            width,height=target[2]
            profile=old if old.get('screen_size')==[width,height] else {}
            profile.update(package='WeChatAppEx',screen_size=[width,height])
            session=WeChatSession(target,profile,self.stop)
            image=session.raw_capture()
            update_region(profile,image)
            self.window_target=target
            self.q.put(('bound',('wechat',profile)))
            if main_selected:
                self.q.put(('live_stage',None))
            if main_selected and profile.get('region'):
                from wechat_tasks import formation_stage
                observed=formation_stage(image,session.box())
                if observed and not self.stop.is_set():self.report_stage(observed)
        self.begin('绑定微信',work)

    def get_session(self):
        if self.wechat:
            from wechat_backend import WeChatSession
            if not self.window_target:raise ValueError('请先绑定微信')
            from wechat_backend import size
            if size(self.window_target[0])!=self.window_target[2]:
                raise ValueError('窗口已调整，请点「绑定微信」重新识别游戏区')
            return WeChatSession(self.window_target,copy.deepcopy(self.profiles['wechat']),self.stop)
        client=self.get_client();profile=copy.deepcopy(self.profiles.get(client.serial,{}))
        return Session(client,profile,self.stop)
    def save_settings(self):
        self.settings.update({'adb_path':self.adb.get().strip(),'serial':self.serial.get(),'profiles':self.profiles})
        engine.atomic_save(engine.CONFIG,self.settings)
    def update_binding(self):
        p=self.profiles.get(self.serial.get(),{})
        if self.wechat:
            if not self.window_target:
                self.binding.set('打开微信小游戏后点击「绑定微信」。请允许屏幕录制，自动点击还需辅助功能权限。' if ui.MAC else '打开游戏后点击「绑定微信」')
                return
            label='微信已绑定'
            if p.get('region'):
                label+=(' · 自动操作时请保持游戏在前台且无遮挡，同时按 Control + Option + Command 停止。'
                        if ui.MAC else ' · 请勿最小化游戏，操作时微信可能切到前台')
            else:label+=' · 钓鱼、寻宝可自动定位，其他活动请先校准区域'
            self.binding.set(label)
            return
        self.binding.set('绑定游戏：'+p['package']+'；安卓尺寸：'+str(p.get('screen_size'))+'；最近逻辑画面：'+str(p.get('last_logical_display','待重新绑定'))+'（运行时动态检查）' if p.get('package') else '当前设备尚未绑定游戏。')
    def browse_adb(self):
        if not self.idle():return
        path=filedialog.askopenfilename(title='选择已安装的 adb.exe',filetypes=[('ADB','adb.exe'),('EXE','*.exe')])
        if path:self.adb.set(path)
    def device_changed(self,event=None):
        if self.busy():self.stop.set()
        self.update_binding()
    def begin(self,label,work,delay=0):
        if not self.idle():return
        self.task_label=label
        self.stop.clear();self.status.set(f'{label}：正在处理。')
        def runner():
            try:
                if delay and self.stop.wait(delay):return
                work()
            except Exception as e:
                self.q.put(('status','已停止。' if self.stop.is_set() else '已暂停：'+str(e)))
                self.q.put(('log',str(e)))
            finally:self.stop.set();self.q.put(('done',label))
        self.worker=threading.Thread(target=runner,daemon=True);self.worker.start()
    def refresh(self):
        try:client=self.get_client()
        except Exception as e:messagebox.showerror('ADB 路径',str(e));return
        self.begin('刷新设备',lambda:self.q.put(('devices',client.devices())))
    def connect(self):
        try:client=self.get_client();address=self.address.get().strip()
        except Exception as e:messagebox.showerror('连接失败',str(e));return
        def work():
            self.q.put(('log',client.connect_local(address)))
            self.q.put(('devices',client.devices()))
        self.begin('连接本机端口',work)
    def bind_game(self):
        try:client=self.get_client()
        except Exception as e:messagebox.showerror('连接失败',str(e));return
        old=copy.deepcopy(self.profiles.get(client.serial,{}))
        def work():
            target=client.resolve_target(preferred=old.get('package'),stop=self.stop)
            package=target.package
            if package.startswith('com.android.') or package in ('app.lawnchair','android'):
                raise AdbError('当前是安卓桌面或系统界面，请先在模拟器内打开游戏。')
            image=client.screenshot(self.stop,physical_id=target.physical_id)
            if client.resolve_target(preferred=package,stop=self.stop)!=target:
                raise AdbError('绑定过程中游戏画面发生变化，请重试。')
            profile=old if old.get('package')==package and old.get('screen_size')==list(image.size) else {}
            profile.update({'package':package,'screen_size':list(image.size),
                            'last_logical_display':target.logical_id,'last_physical_display':target.physical_id})
            profile.setdefault('region',[0,0,1,1]);profile.setdefault('points',{})
            self.q.put(('log',f'已确认游戏画面：逻辑编号={target.logical_id}，物理显示器ID={target.physical_id}，截图={image.width}×{image.height}。'))
            self.q.put(('bound',(client.serial,profile)))
        self.begin('绑定当前游戏',work)
    def calibrate(self,mode):
        try:session=self.get_session()
        except Exception as e:messagebox.showerror('未连接',str(e));return
        serial=self.serial.get()
        def work():
            session.guard(force=True);image=session.raw_capture()
            if mode!='region':image=image.crop(session.box())
            self.q.put(('calibration',(mode,image,serial,copy.deepcopy(session.profile))))
        self.begin('读取后台画面',work)

    def show_calibration(self,mode,image,serial,profile):
        dialog=tk.Toplevel(self.root);dialog.title({'region':'选择完整游戏区域','points':'点击位置校准','preview':'后台截图预览','hunt_regions':'围猎文字识别区域','desktop':'框选 MuMu 游戏画面'}[mode])
        width_limit=max(800,self.root.winfo_screenwidth()-100) if mode=='desktop' else 800
        scale=min(1,width_limit/image.width,max(350,self.root.winfo_screenheight()-230)/image.height)
        w,h=round(image.width*scale),round(image.height*scale)
        help_text='请框选游戏画面，保留游戏内部底栏，排除 MuMu 标题栏、边栏和外侧黑边。' if mode=='desktop' else '请排除顶部工具栏，保留游戏底栏。区域拖动框选，点击位置请选择动作后单击截图。'
        ttk.Label(dialog,text=help_text,padding=6).pack()
        point_choice=tk.StringVar(value='准备前进')
        hint=tk.StringVar(value='请选择区域。' if mode in ('region','desktop') else '单击只记录位置，不会在游戏里点击。')
        if mode=='points':
            ttk.Combobox(dialog,textvariable=point_choice,values=list(POINT_LABELS),state='readonly',width=25).pack()
        region_labels={'个人分数（只框顶部数字）':'score','锁定数量（只框x数字）':'stock','主页200倍场':'lobby_multiplier','场内200倍场':'arena_multiplier'}
        region_choice=tk.StringVar(value=next(iter(region_labels)))
        regions=copy.deepcopy(profile.get('hunt_regions',{}))
        if mode=='hunt_regions':
            ttk.Combobox(dialog,textvariable=region_choice,values=list(region_labels),state='readonly',width=32).pack()
            hint.set('选择一个区域名称，然后拖动框选；可连续设置多个区域，最后保存。')
        canvas=tk.Canvas(dialog,width=w,height=h,highlightthickness=0);canvas.pack()
        photo=ImageTk.PhotoImage(image.resize((w,h)));canvas.create_image(0,0,image=photo,anchor='nw');canvas.image=photo
        selected={'start':None,'rect':None,'shape':None};points=copy.deepcopy(profile.get('points',{}))
        def press(e):
            x=max(0,min(w,e.x));y=max(0,min(h,e.y))
            if mode in ('region','hunt_regions','desktop'):selected['start']=(x,y)
            elif mode=='points':
                key=POINT_LABELS[point_choice.get()];points[key]=[x/w,y/h]
                canvas.delete('target');canvas.create_oval(x-5,y-5,x+5,y+5,outline='red',width=2,tags='target')
                hint.set(f'已记录 {point_choice.get()}：{x/w:.3f}, {y/h:.3f}。可切换动作继续记录。')
        def drag(e):
            if mode not in ('region','hunt_regions','desktop') or selected['start'] is None:return
            x,y=selected['start'];xx=max(0,min(w,e.x));yy=max(0,min(h,e.y))
            selected['rect']=[min(x,xx)/w,min(y,yy)/h,max(x,xx)/w,max(y,yy)/h]
            if selected['shape']:canvas.delete(selected['shape'])
            selected['shape']=canvas.create_rectangle(min(x,xx),min(y,yy),max(x,xx),max(y,yy),outline='red',width=2)
            if mode=='hunt_regions' and xx!=x and yy!=y:
                regions[region_labels[region_choice.get()]]=selected['rect']
                hint.set('已记录 '+region_choice.get()+'；可切换区域继续设置。')
        def save(full=False):
            if mode in ('region','desktop'):
                rect=[0,0,1,1] if full else selected['rect']
                if not rect or (rect[2]-rect[0])*image.width<100 or (rect[3]-rect[1])*image.height<180:
                    messagebox.showerror('选区无效','请选择完整竖屏游戏区域。',parent=dialog);return
                if not engine.visual.portrait_game_size((rect[2]-rect[0])*image.width,
                                                       (rect[3]-rect[1])*image.height):
                    messagebox.showerror('选区比例异常','请选择完整竖屏游戏区域。',parent=dialog);return
                if mode=='desktop':
                    left,top,name,bounds=profile.pop('_desktop_snapshot')
                    x0,y0,x1,y1=rect
                    box=[left+round(x0*image.width),top+round(y0*image.height),
                         left+round(x1*image.width),top+round(y1*image.height)]
                    if not (bounds[0]<=box[0]<box[2]<=bounds[2] and bounds[1]<=box[1]<box[3]<=bounds[3]):
                        messagebox.showerror('选区无效','请框选刚才点击的 MuMu 窗口内的游戏画面。',parent=dialog)
                        profile['_desktop_snapshot']=(left,top,name,bounds)
                        return
                    profile['fish_desktop']={'box':box,'window':name,'bounds':bounds}
                else:
                    if self.wechat:
                        from wechat_backend import auto_region
                        if full or rect==[0,0,1,1]:
                            try:rect=auto_region(image)
                            except ValueError as err:
                                messagebox.showerror('未识别游戏区',str(err),parent=dialog);return
                            profile['region_auto']=True
                        else:profile['region_auto']=False
                    profile['region']=rect
                    profile['points']={}
                    profile['hunt_regions']={}
            elif mode=='points':profile['points']=points
            elif mode=='hunt_regions':profile['hunt_regions']=regions
            self.profiles[serial]=profile;self.save_settings();self.update_binding()
            self.status.set('校准已保存；改变游戏区域后请重新核对各动作的点击位置。');dialog.destroy()
        canvas.bind('<ButtonPress-1>',press);canvas.bind('<B1-Motion>',drag);canvas.bind('<ButtonRelease-1>',drag)
        ttk.Label(dialog,textvariable=hint,padding=5,wraplength=760).pack()
        if mode=='region':ttk.Button(dialog,text='自动排除微信工具栏' if self.wechat else '使用完整画面',command=lambda:save(True)).pack(side='left',padx=8,pady=5)
        if mode!='preview':ttk.Button(dialog,text='保存校准',command=save).pack(side='left',padx=8,pady=5)
        ttk.Button(dialog,text='关闭',command=dialog.destroy).pack(side='right',padx=8,pady=5)
        dialog.transient(self.root);dialog.grab_set();dialog.bind('<Escape>',lambda e:dialog.destroy())

    def set_editor(self,data):self.editor.delete('1.0','end');self.editor.insert('end',engine.format_catalog(data))
    def parse_editor(self):return engine.parse_catalog_text(self.editor.get('1.0','end'))
    def save_catalog(self):
        if not self.idle():return
        try:self.catalog=engine.ordered_catalog(self.parse_editor());engine.atomic_save(engine.CATALOG,self.catalog);self.set_editor(self.catalog);self.status.set('图鉴已保存。')
        except Exception as e:messagebox.showerror('保存失败',str(e))
    def restore_catalog(self):
        if not self.idle():return
        try:data=engine.fill_catalog_slots(engine.load(engine.CATALOG,engine.INITIAL_CATALOG.copy()));engine.parse_catalog_text(engine.format_catalog(data))
        except Exception:data=engine.INITIAL_CATALOG.copy()
        self.set_editor(data);self.status.set('已恢复图鉴，请核对后保存。')
    def import_catalog(self):
        if not self.idle():return
        path=filedialog.askopenfilename(title='选择前台版或其他设备保存的 catalog.json',filetypes=[('图鉴 JSON','*.json')])
        if not path:return
        try:
            data=engine.fill_catalog_slots(engine.load(__import__('pathlib').Path(path),{}))
            data=engine.parse_catalog_text(engine.format_catalog(data));self.set_editor(data)
            self.status.set('图鉴已导入到编辑区，请核对后保存。')
        except Exception as e:messagebox.showerror('导入失败',str(e))
    def run_activity(self,label,fn,*,session=None,observe=False,mode=None,calibration=None,max_size=1600,delay=0,requires_region=True):
        if not self.idle():return
        try:
            if session is None:session=self.get_session()
            mode=mode or ACTIVITY_MODES[self.activity_mode.get()]
            server=self.stream_server.get().strip()
            if self.wechat:
                if requires_region and not session.profile.get('region'):raise ValueError('请先校准区域，排除微信顶部工具栏')
                session.observe=observe
                if ui.MAC and not observe:
                    delay=max(3,delay)
                    self.activity_log.append(f'{label}将在 {delay} 秒后启动，请切回游戏窗口并保持无遮挡。')
                self.begin(label,lambda:fn(session),delay)
                return
            if mode=='stream':
                if not server or not Path(server).is_file():
                    raise ValueError('请在窗口上方选择官方 scrcpy 3.3.4 的 scrcpy-server 文件。')
                import av
        except ImportError as error:
            messagebox.showerror('缺少视频解码依赖',f'请更新 requirements.txt 中的依赖。{error}');return
        except Exception as error:
            messagebox.showerror('无法运行',str(error));return
        mode_label=next(name for name,value in FISH_MODES.items() if value==mode)
        def work():
            with activity_transport.transport(session,mode,calibration,server,observe,max_size) as source:
                self.q.put(('log',f'{label}使用{mode_label}。'))
                fn(source)
        self.begin(label+' · '+mode_label,work,delay)

    def run_relic(self,label,fn,delay=0,observe=False):
        def work(source):
            engine.SESSION=source
            try:
                fn()
            finally:
                engine.SESSION=None
        self.run_activity(label,work,observe=observe,delay=delay)
    def open_catalog(self):
        def work():
            engine.send_key(None,'c',self.stop)
            self.q.put(('status','已点击打开图鉴，请确认图鉴并滚到顶部，再扫描。'))
        self.run_relic('打开图鉴',work)
    def scan(self):
        try:
            content=self.editor.get('1.0','end')
            if not any(line.strip() and not line.lstrip().startswith('#') for line in content.splitlines()):self.restore_catalog()
            baseline=self.parse_editor()
        except Exception as e:messagebox.showerror('图鉴错误',str(e));return
        def work():
            result=engine.scan_catalog_pages(None,baseline,self.stop,lambda text:self.q.put(('log',text)))
            if result is not None:self.q.put(('scan',result[0]));self.q.put(('status',f'两页扫描结束，有 {len(result[1])} 条待核对提示；核对后保存。'))
        self.run_relic('扫描图鉴',work)
    def start(self):
        try:
            engine.visual._load();a=int(self.normal.get());b=int(self.protected.get());catalog=self.parse_editor()
            if not 0<=a<=100 or not 0<=b<=100:raise ValueError('阈值须为0–100的整数。')
            if catalog!=engine.load(engine.CATALOG,{}):raise ValueError('请先保存核对后的图鉴。')
            self.settings.update({'normal':a,'protected':b,'continuous':self.continuous.get()});self.save_settings()
        except Exception as e:messagebox.showerror('无法启动',str(e));return
        continuous=self.continuous.get();observe=self.observe.get()
        self.run_relic('遗迹探险',lambda:self.run_game(None,catalog,a,b,continuous,observe),delay=3,observe=observe)
    def request_stop(self):
        self.stop.set()
        self.status.set(self.stop_message())
    def stop_message(self):
        if getattr(self,'task_label','').startswith('围猎'):
            return '正在停止。围猎中请手动确认退场。'
        return '正在停止…' if self.busy() else '已停止。'
    def select_hunt_audio(self):
        path=filedialog.askopenfilename(title='选择萨满提示音',filetypes=[('音频文件',' '.join('*'+ext for ext in sorted(FORMATS))),('所有文件','*')])
        if not path:return
        try:
            path=self.audio_player.validate(path)
            self.hunt_audio_path=path;self.settings['hunt_audio_path']=path
            self.audio_label.set(Path(path).name);self.save_settings()
        except Exception as error:messagebox.showerror('音频文件不可用',str(error))
    def reset_hunt_audio(self):
        self.audio_player.stop();self.hunt_audio_path='';self.settings['hunt_audio_path']=''
        self.audio_label.set(DEFAULT_LABEL);self.save_settings()
    def play_hunt_alert(self):
        path=self.hunt_audio_path
        def play():
            try:self.audio_player.play(path)
            except Exception as error:self.q.put(('log','声音提醒未播放：'+str(error)))
        worker=threading.Thread(target=play,daemon=True);worker.start()
        return worker

    def emit_hunt(self,key,value):
        # Sound runs directly on the recognition worker using asynchronous audio.
        # It does not wait behind UI messages; all widget changes stay on the UI queue.
        if key=='sound':self.play_hunt_alert()
        else:self.q.put((key,value))

    def hunt_session(self):
        if self.wechat and self.window_target:
            from wechat_backend import find,auto_region,capture
            current=find()
            if current[:2]!=self.window_target[:2]:
                raise ValueError('微信游戏窗口已更换，请重新绑定')
            resized=current[2]!=self.window_target[2]
            try:
                region=auto_region(capture(current[0]))
            except ValueError:
                if resized or not self.profiles['wechat'].get('region'):
                    raise
                return self.get_session()
            if resized:
                self.profiles['wechat'].update(screen_size=list(current[2]),region=region,region_auto=True)
                self.window_target=current
                self.update_binding()
                self.activity_log.append('检测到窗口缩放，已重新定位游戏区域。')
            # Recheck the toolbar even after a manual crop at the same window size.
            # Use the correction for this session without erasing other modes' calibration.
            session=self.get_session()
            if region[1]>0 or not session.profile.get('region'):
                session.profile['region']=region
            return session
        return self.get_session()

    def start_hunt(self):
        if not self.idle():return
        try:
            timeout=float(self.hunt_timeout.get())
            if not 3<=timeout<=120:raise ValueError('攻击超时须为3到120秒。')
            session=self.hunt_session()
        except Exception as error:messagebox.showerror('无法启动围猎',str(error));return
        observe=self.hunt_observe.get();rage=self.hunt_rage.get();events=self.hunt_events.get()
        auto_next=self.hunt_auto_next.get();sound=self.hunt_sound.get();pause_low=self.hunt_pause_low.get();pause_unknown=self.hunt_pause_unknown.get()
        self.settings.update({'hunt_auto_next':auto_next,'hunt_sound':sound,'hunt_pause_low_stock':pause_low,'hunt_pause_repeated_unknown':pause_unknown});self.save_settings()
        if self.wechat:
            import wechat_hunt
            self.run_activity('围猎萨满',lambda source:wechat_hunt.run(source,self.stop,self.emit_hunt,
                              observe or events,rage,timeout,auto_next,sound),
                              session=session,observe=observe or events,delay=3)
            return
        self.run_activity('围猎萨满',lambda source:hunt.run(source,self.stop,self.emit_hunt,
                   observe,rage,timeout,session.profile.get('hunt_regions'),observe_events=events,auto_next=auto_next,
                   sound_alert=sound,pause_low_stock=pause_low,pause_repeated_unknown=pause_unknown),
                   session=session,observe=observe or events,delay=3)
    def hotkey(self):
        if ui.MAC:
            # Read modifier flags only. No event tap or global key listener.
            from Quartz import (CGEventSourceFlagsState,kCGEventSourceStateCombinedSessionState,
                                kCGEventFlagMaskControl,kCGEventFlagMaskAlternate,kCGEventFlagMaskCommand)
            mask=kCGEventFlagMaskControl|kCGEventFlagMaskAlternate|kCGEventFlagMaskCommand
            def pressed():return CGEventSourceFlagsState(kCGEventSourceStateCombinedSessionState)&mask==mask
        else:
            try:query=ctypes.windll.user32.GetAsyncKeyState
            except AttributeError:return
            def pressed():return bool(query(0x78)&0x8000)
        prev=False
        while not self.closed.is_set():
            down=pressed()
            if down and not prev:
                self.stop.set()
                self.q.put(('status',self.stop_message()))
            prev=down;self.closed.wait(.08)
    def pump(self):
        try:
            while True:
                key,value=self.q.get_nowait()
                if key=='status':self.status.set(value)
                elif key=='log':
                    self.activity_log.append(value)
                elif key=='devices':
                    self.device_box['values']=value
                    if self.serial.get() not in value:self.serial.set(next((s for s in value if s=='127.0.0.1:16384'),value[0] if value else ''))
                    self.update_binding();self.status.set(f'发现 {len(value)} 个 ADB 连接，请选定一个实例。多个地址可能指向同一个模拟器。')
                elif key=='stage_lookup':self.accept_stage(value)
                elif key=='live_stage':self.sync_stage(value)
                elif key=='treasure':self.treasure.update(*value)
                elif key=='bound':
                    if self.wechat:self.treasure.clear()
                    serial,profile=value;self.profiles[serial]=profile;self.save_settings();self.update_binding();self.status.set('已绑定，可启动任务')
                    self.activity_log.append(self.binding.get())
                elif key=='calibration':self.show_calibration(*value)
                elif key=='sound':self.play_hunt_alert()
                elif key=='notify':messagebox.showwarning('围猎已暂停',value)
                elif key in ('scan','catalog_update'):
                    if key=='catalog_update':self.catalog=dict(value)
                    self.set_editor(value)
                elif key=='done' and self.status.get().startswith('正在停止'):self.status.set('已停止。')
        except queue.Empty:pass
        if not self.closed.is_set():self.root.after(100,self.pump)
    def close(self):
        self.stop.set();self.closed.set()
        # Allow an in-flight key or pointer press to release in its finally block.
        if self.worker and self.worker.is_alive():self.worker.join(timeout=.25)
        try:self.audio_player.stop()
        finally:self.root.destroy()

if __name__=='__main__':
    try:ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError,OSError):pass
    if ui.MAC or getattr(sys,'frozen',False) or '--wechat' in sys.argv:
        App.wechat=True
        engine.CONFIG=engine.DATA/'wechat_settings.json'
        engine.CATALOG=engine.DATA/'wechat_catalog.json'
        FISH_MODES[WECHAT_MODE]='wechat'
        FISH_LATENCY_DEFAULTS['wechat']=35
    root=tk.Tk()
    if ui.MAC:
        # Load the Cocoa bridges on the main thread before starting workers.
        import AppKit, Quartz, ScreenCaptureKit
    if sys.platform=='win32' and getattr(sys,'frozen',False):
        root.iconbitmap(str(engine.ROOT/'water.ico'))
    app=App(root)
    if '--check-package' in sys.argv:
        from package_check import check
        check(app)
        app.close()
        sys.exit()
    if app.wechat and '--bind-main' in sys.argv:
        page,observe,duration,change=app.main_controls
        app.tabs.select(page)
        if '--main-stage' in sys.argv:app.accept_stage(sys.argv[sys.argv.index('--main-stage')+1])
        if '--main-minutes' in sys.argv:
            duration.set(sys.argv[sys.argv.index('--main-minutes')+1])
        change.set('--change-on-defeat' in sys.argv)
        observe.set('--enable-input' not in sys.argv)
        root.after(200,app.bind_wechat)
    if app.wechat and '--bind-hunt' in sys.argv:
        app.tabs.select(app.hunt_page)
        root.after(200,app.bind_wechat)
    if app.wechat and '--bind-fishing' in sys.argv:
        app.tabs.select(app.fish_page)
        root.after(200,app.bind_wechat)
    if app.wechat and '--treasure' in sys.argv:
        app.tabs.select(app.treasure.page)
    root.mainloop()
