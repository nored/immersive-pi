#!/usr/bin/env python3
"""Fit a 360 degree photo to the room and store it as plain pixels for the Pis.

    prepare_heath.py photo.jpg heath-360.rgb          photo: whole sphere (2:1), or already cut to +14..-26 degrees

Black on these walls is a mid grey with about 15 % of the light of white. So the wanted light on the wall is worked out
first, with every area brighter than that grey, and the grey the wall adds by itself is then taken off again. That keeps
shadows readable and gives the colours back their strength.
Photo in use: "Epping Forest 02", Poly Haven, CC0."""
import sys

import cv2
import numpy as np

WIDTH, HEIGHT, UP, DOWN = 11520, 1280, 14, 26
WALL = .13                                                                # light of black on the wall, white = 1
GREY = np.float32([.0722, .7152, .2126])
a = cv2.imread(sys.argv[1])
if a.shape[1] == 2 * a.shape[0]:
    a = a[round(a.shape[0] * (90 - UP) / 180):round(a.shape[0] * (90 + DOWN) / 180)]
a = cv2.resize(a, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA if a.shape[1] > WIDTH else cv2.INTER_CUBIC)
a = (a.astype(np.float32) / 255) ** 2.2
m = WIDTH // 8
a = np.concatenate([a[:, -m:], a, a[:, :m]], 1)                           # the picture is round
light = np.maximum(a @ GREY, .002)
log = np.log2(light)
box = lambda x: cv2.boxFilter(x, -1, (121, 121), borderType=cv2.BORDER_REFLECT)
mean = box(log)
var = box(log * log) - mean * mean
k = var / (var + .8)
base = box(k) * log + box(mean * (1 - k))                                 # areas, with the edge between tree and sky kept
low, high = np.percentile(base[::4, ::4], [2, 98])
area = np.clip((base - low) / (high - low), -.15, 1.1)
wanted = 2 ** (np.log2(.20) + area * np.log2(.62 / .20) + np.clip(log - base, -2.5, 2) * 1.05)
b = a / light[..., None]
b = np.maximum(1 + (b - 1) * 1.12, 0) * wanted[..., None]
b = np.maximum(b - WALL, 0) / (1 - WALL)
over = b.max(2, keepdims=True)
b = b / np.maximum(1, over / .98)                                         # too bright for its colour: keep the hue
b = (np.clip(b, 0, 1)[:, m:-m] ** (1 / 2.2) * 255 + .5).astype(np.uint8)
b[..., ::-1].tofile(sys.argv[2])
cv2.imwrite(sys.argv[2] + '.png', b)
