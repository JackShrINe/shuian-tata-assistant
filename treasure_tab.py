# SPDX-License-Identifier: GPL-3.0-only
"""Tk views stay on the UI thread. Capture and solving share the app worker."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk
import desktop_ui as ui
import wechat_treasure as treasure
from treasure.pipeline import recommend, summary


def highlights(cells, probabilities):
    certain = {i for i, c in enumerate(cells)
               if c == 'K' or (c == '?' and probabilities[i] == 1)}
    uncertain = {i: probabilities[i] for i, c in enumerate(cells)
                 if c == '?' and 0 < probabilities[i] < 1}
    peak = max(uncertain.values(), default=0)
    return certain, {i for i, p in uncertain.items() if p == peak}


def percent(p, small=False):
    if p == 1:
        return '100%'
    if p == 0:
        return '0%'
    if small:
        return '<1%' if p < .01 else f'{min(99, round(100*p))}%'
    return '<0.1%' if p < .001 else f'{min(99.9, round(100*p, 1)):.1f}%'


class TreasureTab:
    def __init__(self, app):
        self.app = app
        self.page = ttk.Frame(app.tabs, padding=(10, 6))
        app.tabs.add(self.page, text='水岸寻宝')
        self.generation = 0
        self.active = self.view = self.photo = None
        self.automatic = False
        self.limit = tk.StringVar(value='10')
        bar = ttk.Frame(self.page)
        bar.pack(fill='x')
        self.watch = ttk.Button(bar, text='仅观察', command=lambda: self.start(True))
        self.watch.pack(side='left')
        self.auto = ttk.Button(bar, text='自动挖宝', style='Go.TButton', command=lambda: self.start(False))
        self.auto.pack(side='left', padx=(6, 8))
        ttk.Label(bar, text='上限').pack(side='left')
        ttk.Spinbox(bar, from_=1, to=30, textvariable=self.limit, width=3).pack(side='left', padx=4)
        ttk.Label(bar, text='次').pack(side='left')
        ttk.Button(bar, text='保存记录', command=self.save).pack(side='right')
        ttk.Button(bar, text='打开截图', command=self.open).pack(side='right', padx=5)
        self.inventory = ttk.Label(self.page, foreground=ui.INK, anchor='w')
        self.inventory.pack(fill='x', pady=(4, 2))
        self.inventory.bind('<Configure>', lambda e: self.inventory.configure(wraplength=max(180, e.width-8)))
        info = ttk.Frame(self.page)
        info.pack(fill='x', pady=(0, 4))
        self.hint = ttk.Label(info, font=ui.BOLD, foreground=ui.ACCENT, width=1)
        self.hint.pack(side='left', fill='x', expand=True)
        ttk.Label(info, text='■ 确定', foreground='#9f6200').pack(side='left', padx=10)
        ttk.Label(info, text='■ 其余最高', foreground=ui.ACCENT).pack(side='left', padx=2)
        area = ttk.Frame(self.page)
        area.pack(fill='both', expand=True)
        area.rowconfigure(0, weight=1)
        self.preview, self.grid = [tk.Canvas(area, width=1, height=1, highlightthickness=0,
                                            bg=ui.BG if i == 0 else ui.WHITE) for i in range(2)]
        for i, canvas in enumerate((self.preview, self.grid)):
            area.columnconfigure(i, weight=2+i, uniform='game')
            canvas.grid(row=0, column=i, sticky='nsew')
            canvas.bind('<Configure>', self.draw)
        app.tabs.bind('<<NotebookTabChanged>>', self.on_switch, add='+')
        self.clear()

    def on_switch(self, _event):
        selected = self.app.tabs.select() == str(self.page)
        self.app.activity_log.compact = selected
        self.app.activity_log.resize()
        if not selected and self.active and self.app.worker is self.active:
            if self.active.is_alive():
                self.app.request_stop()

    def clear(self):
        self.generation += 1
        self.view = self.photo = None
        self.inventory.configure(text='绑定微信后进入寻宝页面，或打开本地游戏截图')
        self.hint.configure(text='等待识别')
        self.draw()

    def start(self, observe):
        app = self.app
        if self.active and self.active.is_alive() and app.worker is self.active:
            if observe:
                app.request_stop()
            else:
                app.status.set('请先停止当前任务，再启动自动挖宝')
            return
        if not app.idle():
            return
        try:
            session = app.get_session()
            if not observe and (not self.limit.get().isdecimal() or len(self.limit.get()) > 2
                                or not 1 <= int(self.limit.get()) <= 30):
                raise ValueError('挖掘上限应为 1 到 30 次')
            limit = 10 if observe else int(self.limit.get())
        except (RuntimeError, ValueError) as exc:
            messagebox.showerror('无法启动寻宝', str(exc))
            return
        session.observe = observe
        self.clear()
        generation = self.generation

        def emit(key, value):
            app.q.put((key, (generation, value) if key == 'treasure' else value))

        def worker():
            treasure.run(session, emit, limit=limit)

        app.begin('观察棋盘' if observe else '自动挖宝', worker, delay=0 if observe else 3)
        self.active = app.worker
        self.automatic = not observe
        self.auto.state(['disabled'])
        self.watch.configure(text='停止观察' if observe else '停止挖宝')
        if not observe:
            app.status.set('3 秒后开始，请切回游戏窗口')
            app.activity_log.append(f'本次最多挖 {limit} 次，每次会消耗游戏内道具。换关自动停止。')
        self.page.after(150, self.check_worker, self.active)

    def check_worker(self, worker):
        if self.active is not worker:
            return
        if worker.is_alive():
            self.page.after(150, self.check_worker, worker)
        else:
            self.watch.configure(text='仅观察')
            self.auto.state(['!disabled'])
            self.active = None

    def open(self):
        if not self.app.idle():
            return
        path = filedialog.askopenfilename(title='选择完整寻宝截图', filetypes=[
            ('游戏截图', '*.png *.jpg *.jpeg *.bmp *.webp'), ('所有文件', '*')])
        if path:
            self.load(path)

    def load(self, path):
        if not self.app.idle():
            return
        self.clear()
        generation = self.generation

        def read():
            view = treasure.from_file(path, self.app.stop)
            if not self.app.stop.is_set():
                self.app.q.put(('treasure', (generation, view)))
                self.app.q.put(('status', view.note or '截图已识别 · 仅预览'))

        self.app.begin('读取寻宝截图', read)

    def save(self):
        view = self.view
        if view is None:
            self.app.status.set('暂无画面可保存')
            return
        if self.active and self.active.is_alive() and self.automatic:
            self.app.status.set('请先停止自动挖宝，再保存记录')
            return
        path = filedialog.asksaveasfilename(initialfile='水岸寻宝识别记录.json', defaultextension='.json',
                                            filetypes=[('识别记录', '*.json')])
        if not path:
            return
        path = Path(path).with_suffix('.json')
        if path.with_suffix('.png').exists() and not messagebox.askyesno('保存截图', '同名截图已存在，覆盖该截图吗？'):
            return
        try:
            view.save(path)
        except Exception as exc:
            messagebox.showerror('保存失败', str(exc))
        else:
            self.app.status.set('已保存游戏截图和识别记录')

    def update(self, generation, view):
        if generation != self.generation:
            return
        self.view = view
        inv, board = view.reading.inventory, view.reading.board
        stage = f'第 {inv.stage} 关' if inv and inv.stage else '宝藏清单'
        if board:
            stage += f' · {board.n}×{board.n}'
        self.inventory.configure(text=stage+'    '+(summary(inv) if inv else '等待识别'))
        hint = view.note
        if view.result:
            index, p, why = recommend(view.reading, view.result)
            hint = why if index is None else f'第 {index//board.n+1} 行 · 第 {index%board.n+1} 列    {percent(p)}'
        elif view.note and ('反馈' in view.note or '手动' in view.note):
            self.app.activity_log.append(view.note)
        self.hint.configure(text=hint, foreground=ui.ACCENT if view.result else ui.MUTED)
        self.draw()

    def draw(self, event=None):
        for canvas in (self.preview, self.grid):
            canvas.delete('all')
        pw, ph = self.preview.winfo_width(), self.preview.winfo_height()
        w, h = self.grid.winfo_width(), self.grid.winfo_height()
        if min(w, h, pw, ph) < 3:
            return
        view = self.view
        if view is None:
            self.preview.create_text(pw/2, ph/2, text='等待游戏画面', font=ui.FONT, fill=ui.MUTED)
        else:
            image, _ = view.surface()
            picture = Image.fromarray(image[:, :, ::-1])
            picture.thumbnail((pw, ph), Image.Resampling.BILINEAR)
            self.photo = ImageTk.PhotoImage(picture)
            self.preview.create_image(pw/2, ph/2, image=self.photo)
        if not view or not view.reading.board:
            self.grid.create_text(w/2, h/2, text='等待棋盘' if view else '识别后显示推荐位置',
                                  font=ui.FONT, fill=ui.MUTED)
            return
        board = view.reading.board
        n = board.n
        tile = min(w, h)/n
        if tile < 24:
            self.grid.create_text(w/2, h/2, text='请拉高窗口或收起记录查看棋盘', font=ui.FONT, fill=ui.MUTED)
            return
        ox, oy = (w-n*tile)/2, (h-n*tile)/2
        certain, peak = set(), set()
        cells = board.cells
        if view.result:
            cells = view.reading.cells
            probs = view.result.probabilities
            certain, peak = highlights(cells, probs)
        for i, c in enumerate(cells):
            r, col = divmod(i, n)
            x, y = ox+col*tile, oy+r*tile
            text = {'?':'未挖', '.':'·', 'H':'命中', 'D':'已挖', 'K':'100%', '!':'待确认'}[c]
            if c == '?' and view.result:
                text = percent(probs[i], tile < 42)
            bg, edge, fg = '#f4f7fa', '#dce5eb', ui.MUTED
            if i in certain:
                bg, edge, fg = '#ffedbf', '#c68a1e', '#804900'
            elif i in peak:
                bg, edge, fg = '#d5f3e9', ui.ACCENT, '#08655f'
            elif c == '!':
                bg, edge, fg = '#ffeae3', '#d79073', '#a53d21'
            elif c in '.HD':
                bg = '#e3ebf2'
            emph = i in certain or i in peak
            size = max(7, min(17, int(tile*.32 if tile < 42 else tile*.29)))
            self.grid.create_rectangle(x+2, y+2, x+tile-2, y+tile-2,
                                       fill=bg, outline=edge, width=2 if emph else 1)
            self.grid.create_text(x+tile/2, y+tile/2, text=text, fill=fg,
                                  font=(ui.FONT[0], -size, 'bold' if emph else 'normal'))
