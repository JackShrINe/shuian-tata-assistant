"""GPL-3.0-only. Fishing detector/controller with guarded WeChat and ADB input.
Source: https://github.com/zz11-m/tt_fish, zz11-m and contributors.
"""
import time
from pathlib import Path
import sys
from visual import BlankFrame

SOURCE=Path(__file__).resolve().parent/'third_party'/'tt_fish'
BLANK_TIMEOUT=3.

def components():
    if str(SOURCE) not in sys.path:sys.path.insert(0,str(SOURCE))
    from fisher.config import DEFAULTS
    from fisher.controller import Controller
    from fisher.vision import Detector,LABELS
    import numpy as np
    return DEFAULTS,Controller,Detector,LABELS,np

def timing_ready(controller,stop,now=time.perf_counter,*,frame_time=None):
    # Re-plan AFTER the Android package/display guard; never fire a stale HIT.
    if stop.is_set():return False
    plan=controller.phase.plan(now())
    if plan.get('action')!='HIT':return False
    delay=max(0,plan.get('send_at',now())-now())
    if delay>.1:return False
    if delay and stop.wait(delay):return False
    if stop.is_set():return False
    current=now()
    if frame_time is not None and current-frame_time>.20:return False
    deadline=plan.get('valid_until')
    if deadline is not None and current>deadline:return False
    check=controller.phase.plan(current)
    return check.get('action')=='HIT' and check.get('send_at',current)<=current+.003


class WeChatFishing:
    """Use a private crop. Never change calibration for the other games."""
    def __init__(self,session,space=False):
        self.session=session
        self.keyboard=None
        self.crop=None
        self.press_time=None
        if space:
            if sys.platform!='win32':raise ValueError('前台空格仅适用于 Windows')
            from fisher.windows import Windows
            self.keyboard=Windows()

    def capture_bgr(self):
        import cv2
        import numpy as np
        s=self.session
        raw=s.raw_capture()
        self.frame_time=s.frame_time
        if self.crop is None:
            from fisher.autocrop import locate_fishing_crop
            pixels=cv2.cvtColor(np.asarray(raw),cv2.COLOR_RGB2BGR)
            try:
                x,y,w,h=locate_fishing_crop(pixels,detector=self.detector)
                self.crop=(x,y,x+w,y+h)
            except ValueError:
                # A manually selected region is only useful if the same controls match.
                if not s.profile.get('region') or s.profile.get('region_auto'):raise
                x,y,r,b=s.box()
                if self.detector.detect(pixels[y:b,x:r])[0].state=='UNKNOWN':raise
                self.crop=(x,y,r,b)
        return cv2.cvtColor(np.asarray(raw.crop(self.crop)),cv2.COLOR_RGB2BGR)

    def send(self,obs,check):
        s=self.session
        if s.observe:raise RuntimeError('仅观察模式禁止操作')
        if self.keyboard is not None:
            win=self.keyboard
            s.guard()
            if not win.foreground_matches(s.hwnd):
                raise RuntimeError('游戏已失去焦点。请重新启动钓鱼并在 3 秒内切回游戏，或取消「前台空格」使用后台点击')
            if not check():return False
            def ready():
                s.guard()
                return not s.stop.is_set() and time.perf_counter()-self.frame_time<(.20 if obs.state=='TIMING' else .6)
            sent=win.tap_space(s.hwnd,35,s.stop.is_set,guard=ready)
            if win.interrupted or not win.foreground_matches(s.hwnd):
                raise RuntimeError('游戏失去焦点，已停止发送空格')
            self.press_time=win.last_key_down_at
            return sent
        if ('fish_action' in s.profile.get('points',{}) and s.profile.get('region')
                and all(abs(a-b)<=3 for a,b in zip(self.crop,s.box()))):
            sent=s.tap('fish_action',before_input=check)
        else:
            l,t,r,b=self.crop
            # Standard fishing button and the separate result claim button.
            y=528 if obs.variant=='claim' else 493
            sent=s.gesture(round((l+r)/2),round(t+(b-t)*y/598),before_input=check)
        if sent:self.press_time=s.press_time
        return sent


def run(session,stop,emit,observe=True,continuous=True,max_casts=20,max_minutes=15,
        auto_timing=True,input_latency=150,interval=.1):
    defaults,Controller,Detector,labels,np=components()
    cfg=dict(defaults,continuous_fishing=continuous,max_casts=max_casts,
             max_session_minutes=max_minutes,input_latency_ms=input_latency,
             adaptive_latency=False,calibrate_speed=False,timing_mode='phase')
    wechat=isinstance(session,WeChatFishing)
    if wechat:cfg['entry_settle_ms']=60
    detector=Detector(SOURCE/'assets/templates');controller=Controller(cfg)
    if wechat:session.detector=detector
    capture=session.capture_bgr if hasattr(type(session),'capture_bgr') else session.capture_game
    started=time.perf_counter()
    controller.reset(started);previous=None;last_report=0;durations=[]
    blank_since=None
    recovering=False
    while not stop.is_set():
        begin=time.perf_counter()
        try:image=capture()
        except BlankFrame as error:
            if not wechat:raise
            if stop.is_set():return
            if blank_since is None:
                blank_since=begin
                controller.capture_gap()
                recovering=True
                previous=None
                emit('status','钓鱼画面暂时空白，正在重新截图…')
            if time.perf_counter()-blank_since>=BLANK_TIMEOUT:
                raise BlankFrame(f'连续 {BLANK_TIMEOUT:g} 秒未取得钓鱼画面，请还原微信游戏窗口后重试') from error
            if stop.wait(.035):return
            continue
        except ValueError:
            if not wechat or session.crop is not None or time.perf_counter()-started>=BLANK_TIMEOUT:raise
            emit('status','正在定位钓鱼画面…')
            if stop.wait(.2):return
            continue
        frame_time=getattr(session,'frame_time',begin)
        captured=time.perf_counter()
        if blank_since is not None:
            emit('log',f'已重新取得截图，空白持续 {(captured-blank_since)*1000:.0f} 毫秒。')
            blank_since=None
        pixels=image if isinstance(image,np.ndarray) else np.array(image.convert('RGB'))[:,:,::-1].copy()
        observation,_=detector.detect(pixels)
        now=time.perf_counter();durations.append((captured-begin,now-captured,now-frame_time))
        if now-last_report>=10:
            grab,recognize,age=(1000*sum(values)/len(durations) for values in zip(*durations))
            emit('log',f'钓鱼每帧平均：取图 {grab:.1f} 毫秒，识别 {recognize:.1f} 毫秒，画面估计年龄 {age:.1f} 毫秒。')
            last_report=now;durations=[]
        # An animation can still show an end cap with no readable float.
        # Don't let a prediction based on the previous target trigger an input.
        if wechat and observation.state=='TIMING' and (observation.marker is None or observation.target is None
                or observation.track_left is None or observation.track_right is None):
            observation.state='UNKNOWN'
        decision=controller.step(observation,frame_time,now)
        # The first float after a gap seeds the clock with an assumed direction.
        # Keep the fast bite path, but wait for two new track samples before HIT.
        if recovering and controller.candidate_count>=2:
            recovering=False
        detail=decision.reason
        if recovering and decision.action=='HIT':
            detail='画面已恢复，正在确认鱼漂方向'
        elif wechat and decision.action=='HIT' and decision.send_at is not None and decision.send_at>now:
            # Avoid adding a new log line for every millisecond of the countdown.
            detail='正在跟踪鱼漂，等待进入黄条'
        reason=f'{labels.get(observation.state,observation.state)}：{detail}'
        if observe:reason='仅观察 · '+reason
        if reason!=previous:
            emit('status',reason);emit('log',reason);previous=reason
        if not observe:
            if decision.pause:raise RuntimeError('钓鱼助手：'+decision.reason)
            if decision.action and not (recovering and decision.action=='HIT'):
                if decision.action=='HIT' and not auto_timing:
                    emit('status','请手动完成黄条判定。')
                else:
                    action=decision.action
                    if action=='HIT':
                        # Distant plans are observed again rather than blocking on old frames.
                        if decision.send_at is not None and decision.send_at-now>.25:
                            if stop.wait(min(interval,.1)):return
                            continue
                        check=lambda:timing_ready(controller,stop,frame_time=frame_time if wechat else None)
                    else:
                        # Re-check frame freshness after the package/display guard as well.
                        check=lambda: not stop.is_set() and time.perf_counter()-frame_time<=(.6 if wechat else 2)
                    input_started=time.perf_counter()
                    sent=session.send(observation,check) if wechat else session.tap('fish_action',before_input=check)
                    if sent:
                        finished=time.perf_counter()
                        controller.commit(action,session.press_time if wechat else finished)
                        title={'CAST':'下钩','HOOK':'提竿','HIT':'黄条判定','CLOSE':'收下'}.get(action,action)
                        emit('log',f'已操作{title}，等待及发送共 {(finished-input_started)*1000:.0f} 毫秒。')
                    else:emit('log','已跳过过期/未到期钓鱼操作，等待新截图。')
        if stop.wait(max(0,interval-(time.perf_counter()-begin))):return
