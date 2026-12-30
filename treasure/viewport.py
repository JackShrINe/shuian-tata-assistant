# SPDX-License-Identifier: GPL-3.0-only
"""Separate the optional pale WeChat services sidebar from the game surface."""
import cv2
import numpy as np


def game_viewport(image):
    h,w=image.shape[:2]
    hsv=cv2.cvtColor(image[:,:,:3],cv2.COLOR_BGR2HSV)
    vivid=np.mean(hsv[int(h*.08):int(h*.92),:,1]>75,axis=0)
    ids=np.flatnonzero(vivid>.35)
    if not len(ids):return (0,0,w,h)
    runs=np.split(ids,np.where(np.diff(ids)>1)[0]+1)
    for run in sorted(runs,key=len,reverse=True):
        left,right=int(run[0]),int(run[-1]+1)
        if left>w*.15 and right>w*.98 and .4<(w-left)/h<.8 and vivid[:left].mean()<.18:
            return (left,0,w-left,h)
    return (0,0,w,h)
