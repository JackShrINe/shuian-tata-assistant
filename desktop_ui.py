"""Compact notebook and independent activity log for the desktop assistant."""
import tkinter as tk
from tkinter import ttk
import time
import sys

INK='#20354b'
MUTED='#536b80'
ACCENT='#08786e'
BG='#edf2f6'
WHITE='#ffffff'
MAC=sys.platform=='darwin'
FONT=('PingFang SC' if MAC else 'Microsoft YaHei UI',-14)
BOLD=(*FONT,'bold')


def setup(root,wechat):
    root.geometry(f"{min(712 if wechat else 920,root.winfo_screenwidth()-40)}x{min(628,root.winfo_screenheight()-100)}")
    root.minsize((570 if MAC else 504) if wechat else 840,400 if wechat else 480)
    root.configure(bg=BG)
    style=ttk.Style(root)
    style.theme_use('clam')
    style.configure('.',font=FONT,foreground=INK,background=WHITE)
    style.configure('TButton',width=0,padding=(8,3),background='#eef4f7',
                    bordercolor='#dbe4eb',lightcolor='#eef4f7',darkcolor='#eef4f7')
    style.map('TButton',background=[('pressed','#c6dce4'),('active','#dcebf1')])
    for name,color,hover,fg in [('Go',ACCENT,'#08655f',WHITE),('Stop','#ffeded','#ffdddd','#ae3434')]:
        style.configure(name+'.TButton',background=color,foreground=fg,bordercolor=color,lightcolor=color,darkcolor=color)
        style.map(name+'.TButton',background=[('pressed',hover),('active',hover)])
    style.configure('TCheckbutton',padding=(1,3))
    style.map('TCheckbutton',background=[('active','#e8f6f3')])
    # Keep clam's indicator when a native Windows tick is unavailable.
    source=next((t for t in ('vista','winnative') if t in style.theme_names()),None)
    if source:
        style.element_create('Native.Checkbutton.indicator','from',source,'Checkbutton.indicator')
        style.layout('TCheckbutton',[
            ('Checkbutton.padding',{'sticky':'nswe','children':[
                ('Native.Checkbutton.indicator',{'side':'left'}),
                ('Checkbutton.focus',{'side':'left','sticky':'w','children':[
                    ('Checkbutton.label',{'sticky':'nswe'})]})]})])
    style.configure('TNotebook',bordercolor=BG,lightcolor=WHITE,darkcolor=WHITE)
    style.configure('TNotebook',background=BG,borderwidth=0,tabmargins=0)
    style.configure('TNotebook.Tab',padding=(12,5),bordercolor=BG,lightcolor=BG,darkcolor=BG,background=BG,foreground=MUTED,borderwidth=0)
    style.map('TNotebook.Tab',background=[('selected',ACCENT),('active','#dce8ef')],foreground=[('selected',WHITE)])
    style.configure('TEntry',padding=3,bordercolor='#ccd9e2',fieldbackground=WHITE,insertcolor=INK)
    if MAC:
        style.map('TCombobox',fieldbackground=[('readonly',WHITE)],foreground=[('readonly',INK)])
    style.configure('TScrollbar',arrowsize=12,background='#d6e1e9',troughcolor='#f3f6f8',borderwidth=0)
    root.option_add('*Entry.font',FONT)
    root.option_add('*TCombobox.font',FONT)


class Pages(ttk.Notebook):
    def page(self,title,padding=0):
        outer=ttk.Frame(self)
        self.add(outer,text=title)
        canvas=tk.Canvas(outer,bg=WHITE,borderwidth=0,highlightthickness=0,width=1,height=1)
        bar=ttk.Scrollbar(outer,command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set,yscrollincrement=12)
        bar.pack(side='right',fill='y')
        canvas.pack(fill='both',expand=True)
        page=ttk.Frame(canvas,padding=padding)
        item=canvas.create_window(0,0,anchor='nw',window=page)
        def resize(event):
            w=event.width
            canvas.itemconfigure(item,width=w)
            for widget in page.pack_slaves():
                if isinstance(widget,ttk.Label):
                    widget.configure(wraplength=max(100,w-56))
                if isinstance(widget,ttk.Frame) and widget.pack_slaves():
                    children=widget.pack_slaves()
                    if all(str(c.pack_info()['side'])=='left' for c in children):
                        flow(widget,children,w-48)
        def scroll(event):
            if str(event.widget).startswith(str(canvas)+'.') and not isinstance(event.widget,(tk.Text,ttk.Combobox)):
                if page.winfo_height()>canvas.winfo_height():
                    canvas.yview_scroll(-3 if event.delta>0 else 3,'units')
        canvas.bind('<Configure>',resize)
        page.bind('<Configure>',lambda e:canvas.configure(scrollregion=(0,0,e.width,e.height+10)))
        self.winfo_toplevel().bind('<MouseWheel>',scroll,add='+')
        return page

    @staticmethod
    def tab_frame(tab_id):
        if isinstance(tab_id,ttk.Frame) and isinstance(tab_id.master,tk.Canvas):
            return tab_id.master.master
        return tab_id

    def select(self,tab_id=None):
        return super().select(self.tab_frame(tab_id))


def flow(row,children,width):
    # Keep field captions and their inputs on the same line.
    for child in children:child.pack_forget()
    def arrange(event=None):
        limit=event.width if event else width
        x=y=h=0
        for i,c in enumerate(children):
            cw,ch=c.winfo_reqwidth(),c.winfo_reqheight()
            needed=cw
            if isinstance(c,ttk.Label) and i+1<len(children) and isinstance(children[i+1],ttk.Entry):
                needed+=children[i+1].winfo_reqwidth()+8
            if x and x+needed>limit:
                x=0;y+=h+6;h=0
            c.place(x=x,y=y+(30-ch)//2 if ch<30 else y)
            x+=cw+8;h=max(h,ch,30)
        row.configure(height=y+h)
    row.pack_configure(fill='x')
    row.bind('<Configure>',arrange)
    arrange()


class ActivityLog:
    def __init__(self,root,status):
        box=ttk.Frame(root)
        box.pack(side='bottom',fill='x',padx=10,pady=(0,10))
        header=ttk.Frame(box,padding=(10,4))
        header.pack(fill='x')
        ttk.Label(header,text='运行记录',font=BOLD).pack(side='left')
        self.follow=tk.BooleanVar(value=True)
        self.large=False
        self.compact=False
        def toggle():
            self.large=not self.large
            button.configure(text='收起' if self.large else '展开')
            resize()
        button=ttk.Button(header,text='展开',command=toggle,padding=(7,2))
        button.pack(side='right')
        ttk.Checkbutton(header,text='跟随最新',variable=self.follow,
                        command=lambda:self.follow.get() and self.text.see('end')).pack(side='right',padx=8)
        ttk.Label(header,textvariable=status,foreground=ACCENT,width=1).pack(side='left',fill='x',expand=True,padx=12)
        body=tk.Frame(box,bg='#162a3b',height=112)
        body.pack(fill='x')
        body.pack_propagate(False)
        self.text=tk.Text(body,width=1,height=1,state='disabled',font=FONT,wrap='char',
                          background='#162a3b',foreground='#e6f0f5',padx=10,pady=5,
                          relief='flat',highlightthickness=0,spacing3=2)
        bar=ttk.Scrollbar(body,command=self.text.yview)
        bar.pack(side='right',fill='y')
        self.text.configure(yscrollcommand=bar.set)
        self.text.pack(fill='both',expand=True)
        self.empty=tk.Label(self.text,text='等待任务启动，运行记录将在这里显示',font=FONT,fg='#a5bacb',bg='#162a3b')
        self.empty.place(relx=.5,rely=.5,anchor='center')
        self.text.tag_configure('time',foreground='#6dd4c6',font=('Menlo' if MAC else 'Consolas',-14))
        def resize(event=None):
            if event and event.widget!=root:return
            height=root.winfo_height()
            if self.compact and not self.large and height < 555:
                body.pack_forget()
            else:
                if not body.winfo_manager():body.pack(fill='x')
                normal=58 if self.compact else max(82,min(160,int(height*.19)))
                body.configure(height=min(int(height*.42),height-290) if self.large else normal)
            if self.follow.get():self.text.see('end')
        self.resize=resize
        self.text.bind('<Configure>',lambda e:self.text.see('end') if self.follow.get() else None)
        root.bind('<Configure>',resize,add='+')
        def manual_scroll(*args):
            self.text.yview(*args)
            self.follow.set(self.text.yview()[1]>=.999)
        bar.configure(command=manual_scroll)
        self.text.bind('<MouseWheel>',lambda e:root.after_idle(lambda:self.follow.set(self.text.yview()[1]>=.999)),add='+')

    def append(self,value):
        self.empty.place_forget()
        t=self.text
        t.configure(state='normal')
        if t.index('end-1c')!='1.0':t.insert('end','\n',())
        t.insert('end',time.strftime('%H:%M:%S  '),'time')
        t.insert('end',value,())
        if self.follow.get():t.see('end')
        t.configure(state='disabled')
