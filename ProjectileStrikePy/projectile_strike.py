"""
================================================================================
 PROJECTILE STRIKE
 A 2D physics sandbox / artillery laboratory - Python + Pygame edition
================================================================================

WHAT THIS IS
------------
A single-file rewrite (by request) of a C++/SFML "Projectile Strike" design
doc, implemented instead in pure Python + Pygame. There is NO external
physics engine - every projectile is integrated frame by frame using plain
kinematics (F = m*a, then Euler integration of velocity -> position), and
every collision (circle-vs-circle, circle-vs-rectangle, circle-vs-ground) is
hand written below with comments explaining the math.

HOW TO RUN
----------
    pip install pygame
    python projectile_strike.py

CORE LOOP
---------
    Main Menu -> Sandbox -> build a scene (cannon / targets / obstacles)
    -> tune physics -> aim -> fire -> read the telemetry sidebar -> repeat.

CONTROLS (also shown in-game under Settings)
---------------------------------------------
    Mouse Left        : use the currently selected tool (place / select / drag)
    Mouse Wheel        : zoom camera
    Mouse Middle Drag  : pan camera
    UP / DOWN          : adjust cannon angle
    LEFT / RIGHT        : adjust cannon power
    SPACE              : fire
    R                  : reset simulation (clears live projectiles, keeps scene)
    DELETE             : delete selected object
    S                  : quick-save scene
    L                  : quick-load scene
    M                  : toggle physics modifier panel
    T                  : toggle trajectory prediction
    ESC                : pause / back

ARCHITECTURE (mirrors the classes requested in the original design doc)
-------------------------------------------------------------------------
    Game            - owns the window, the clock, and the active GameState
    MainMenu        - title screen
    SettingsMenu    - display / audio / control settings
    Sandbox         - the physics playground: cannon, projectiles, targets,
                       obstacles, physics params, camera, UI, save/load
    Cannon          - position / angle / power / firing
    Projectile      - manually integrated 2D kinematics
    Target          - static or moving hit-target
    Obstacle        - box / circle / ground static collider
    PhysicsWorld    - gravity / wind / drag / mass / restitution / time-scale
    CollisionSystem - circle-circle, circle-rect, circle-ground routines
    TrajectoryPredictor - simulates N steps ahead for the aiming dashed-line
    AudioManager    - loads sfx/music if present, fails gracefully if not
    SaveManager     - JSON scene serialization
    Camera          - world<->screen transform, pan & zoom
    UIManager pieces- Button / Slider / NotificationQueue / PhysicsSidebar

Physics is simulated in SI-ish units (meters, seconds, m/s, m/s^2) and
converted to screen pixels only at draw time via the Camera.
================================================================================
"""

import json
import math
import os
import random
import sys
from dataclasses import dataclass, field, asdict
from enum import Enum, auto
from typing import List, Optional, Tuple

import pygame

# ==============================================================================
# 0. CONFIG / CONSTANTS
# ==============================================================================

WINDOW_W, WINDOW_H = 1280, 720
FPS = 60
FIXED_DT = 1.0 / 120.0          # fixed physics timestep (seconds) - stable integration
MAX_FRAME_TIME = 0.25           # clamp huge frame spikes (alt-tab, breakpoints, etc.)

PPM = 28.0                      # pixels per meter (before camera zoom)
ORIGIN_X = 140.0                # screen-space x of world x=0
ORIGIN_Y = WINDOW_H - 140.0     # screen-space y of world y=0 (ground line)

SIDEBAR_W = 300
TOPBAR_H = 56

SAVE_DIR = "saves"
DEFAULT_SAVE_FILE = os.path.join(SAVE_DIR, "quicksave.json")
ASSET_DIR = "assets"

# ---- Color palette: dark technical / laboratory aesthetic -------------------
COL_BG          = (14, 18, 24)
COL_BG_GRID     = (24, 30, 38)
COL_PANEL       = (20, 26, 34)
COL_PANEL_EDGE  = (46, 58, 72)
COL_ACCENT      = (78, 205, 196)     # teal accent
COL_ACCENT_DIM  = (40, 110, 105)
COL_WARN        = (235, 110, 90)
COL_GOOD        = (120, 220, 130)
COL_TEXT        = (223, 231, 236)
COL_TEXT_DIM    = (140, 152, 163)
COL_GROUND      = (58, 70, 58)
COL_GROUND_EDGE = (90, 110, 90)
COL_CANNON      = (200, 200, 210)
COL_CANNON_SEL  = (255, 210, 90)
COL_TARGET      = (235, 90, 90)
COL_TARGET_HIT  = (120, 220, 130)
COL_BOX         = (120, 140, 170)
COL_CIRCLE_OBS  = (170, 130, 170)
COL_PROJECTILE  = (255, 205, 90)
COL_TRAIL       = (255, 205, 90)
COL_TRAJ_DOT    = (78, 205, 196)
COL_BTN         = (32, 40, 50)
COL_BTN_HOVER   = (44, 56, 70)
COL_BTN_ACTIVE  = (58, 130, 125)
COL_BTN_EDGE    = (60, 74, 90)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def lerp(a, b, t):
    return a + (b - a) * t


def lerp_color(c1, c2, t):
    return tuple(int(lerp(c1[i], c2[i], t)) for i in range(3))


# ==============================================================================
# 1. GAME STATES / TOOLS
# ==============================================================================

class GameState(Enum):
    MAIN_MENU = auto()
    SETTINGS = auto()
    SANDBOX = auto()
    PAUSED = auto()


class Tool(Enum):
    SELECT = auto()
    CANNON = auto()
    TARGET = auto()
    BOX = auto()
    CIRCLE = auto()
    GROUND = auto()
    DELETE = auto()


# ==============================================================================
# 2. SETTINGS
# ==============================================================================

@dataclass
class Settings:
    fullscreen: bool = False
    vsync: bool = True
    brightness: float = 1.0          # 0.5 .. 1.5, applied as a screen overlay
    master_volume: float = 0.8
    music_volume: float = 0.5
    sfx_volume: float = 0.8
    muted: bool = False

    def reset(self):
        d = Settings()
        self.__dict__.update(d.__dict__)

    def effective_music(self):
        return 0.0 if self.muted else self.master_volume * self.music_volume

    def effective_sfx(self):
        return 0.0 if self.muted else self.master_volume * self.sfx_volume


# ==============================================================================
# 3. AUDIO MANAGER  (fails gracefully if assets/mixer are unavailable)
# ==============================================================================

class AudioManager:
    """
    Loads sound effects / music from ASSET_DIR if present. If pygame's mixer
    can't initialize, or a file is missing, playback calls become silent
    no-ops instead of crashing the game.
    """

    SFX_FILES = {
        "hover": "sounds/hover.wav",
        "click": "sounds/click.wav",
        "fire": "sounds/fire.wav",
        "impact": "sounds/impact.wav",
        "target_hit": "sounds/target_hit.wav",
        "obstacle_hit": "sounds/obstacle_hit.wav",
        "save": "sounds/save.wav",
        "load": "sounds/load.wav",
        "settings": "sounds/settings.wav",
    }
    MUSIC_FILE = "music/background.ogg"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.enabled = False
        self.sfx = {}
        try:
            pygame.mixer.init()
            self.enabled = True
        except pygame.error:
            self.enabled = False

        if self.enabled:
            for name, rel in self.SFX_FILES.items():
                path = os.path.join(ASSET_DIR, rel)
                self.sfx[name] = self._safe_load(path)
            self._load_music()

    def _safe_load(self, path):
        if not os.path.isfile(path):
            return None
        try:
            return pygame.mixer.Sound(path)
        except pygame.error:
            return None

    def _load_music(self):
        path = os.path.join(ASSET_DIR, self.MUSIC_FILE)
        if os.path.isfile(path):
            try:
                pygame.mixer.music.load(path)
                pygame.mixer.music.set_volume(self.settings.effective_music())
                pygame.mixer.music.play(loops=-1)
            except pygame.error:
                pass

    def play(self, name: str):
        if not self.enabled:
            return
        snd = self.sfx.get(name)
        if snd is not None:
            snd.set_volume(self.settings.effective_sfx())
            snd.play()

    def apply_volume(self):
        if not self.enabled:
            return
        try:
            pygame.mixer.music.set_volume(self.settings.effective_music())
        except pygame.error:
            pass


# ==============================================================================
# 4. PHYSICS WORLD PARAMETERS
# ==============================================================================

@dataclass
class PhysicsParameters:
    gravity: float = 9.81       # m/s^2, downward
    wind_x: float = 0.0         # m/s^2 lateral force-ish acceleration
    wind_y: float = 0.0
    drag: float = 0.02          # linear drag coefficient
    mass: float = 1.0           # kg, default projectile mass
    restitution: float = 0.30   # bounce energy retained [0..1]
    time_scale: float = 1.0     # simulation speed multiplier

    def reset(self):
        d = PhysicsParameters()
        self.__dict__.update(d.__dict__)

    def as_dict(self):
        return asdict(self)


# ==============================================================================
# 5. CAMERA  (world <-> screen transform, pan & zoom)
# ==============================================================================

class Camera:
    def __init__(self):
        self.offset_x = 0.0   # world-space pan (meters)
        self.offset_y = 0.0
        self.zoom = 1.0

    def world_to_screen(self, wx, wy) -> Tuple[float, float]:
        scale = PPM * self.zoom
        sx = ORIGIN_X + (wx - self.offset_x) * scale
        sy = ORIGIN_Y - (wy - self.offset_y) * scale
        return sx, sy

    def screen_to_world(self, sx, sy) -> Tuple[float, float]:
        scale = PPM * self.zoom
        wx = self.offset_x + (sx - ORIGIN_X) / scale
        wy = self.offset_y + (ORIGIN_Y - sy) / scale
        return wx, wy

    def world_len(self, meters) -> float:
        return meters * PPM * self.zoom

    def zoom_at(self, screen_pos, factor):
        before = self.screen_to_world(*screen_pos)
        self.zoom = clamp(self.zoom * factor, 0.3, 3.0)
        after = self.screen_to_world(*screen_pos)
        # keep the point under the cursor stationary while zooming
        self.offset_x += before[0] - after[0]
        self.offset_y += before[1] - after[1]

    def pan(self, dx_px, dy_px):
        scale = PPM * self.zoom
        self.offset_x -= dx_px / scale
        self.offset_y += dy_px / scale

    def reset(self):
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.zoom = 1.0


# ==============================================================================
# 6. SIMPLE UI WIDGETS
# ==============================================================================

class Button:
    def __init__(self, rect, text, font, on_click=None, toggle_group=None, tag=None):
        self.rect = pygame.Rect(rect)
        self.text = text
        self.font = font
        self.on_click = on_click
        self.hovered = False
        self.active = False           # for toggle-style buttons (tool selection)
        self.toggle_group = toggle_group
        self.tag = tag
        self.enabled = True

    def handle_event(self, event, audio: Optional[AudioManager] = None):
        if not self.enabled:
            return False
        if event.type == pygame.MOUSEMOTION:
            was = self.hovered
            self.hovered = self.rect.collidepoint(event.pos)
            if self.hovered and not was and audio:
                audio.play("hover")
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.rect.collidepoint(event.pos):
                if audio:
                    audio.play("click")
                if self.toggle_group is not None:
                    for b in self.toggle_group:
                        b.active = False
                    self.active = True
                if self.on_click:
                    self.on_click(self)
                return True
        return False

    def draw(self, surf):
        color = COL_BTN_ACTIVE if self.active else (COL_BTN_HOVER if self.hovered else COL_BTN)
        if not self.enabled:
            color = (26, 30, 36)
        pygame.draw.rect(surf, color, self.rect, border_radius=6)
        pygame.draw.rect(surf, COL_BTN_EDGE, self.rect, width=1, border_radius=6)
        txt_col = COL_TEXT if self.enabled else COL_TEXT_DIM
        txt = self.font.render(self.text, True, txt_col)
        surf.blit(txt, txt.get_rect(center=self.rect.center))


class Slider:
    """A horizontal slider bound to a float value in [lo, hi]."""

    def __init__(self, rect, label, lo, hi, get_value, set_value, fmt="{:.2f}"):
        self.rect = pygame.Rect(rect)
        self.label = label
        self.lo = lo
        self.hi = hi
        self.get_value = get_value
        self.set_value = set_value
        self.fmt = fmt
        self.dragging = False

    def _value_to_x(self, value):
        t = clamp((value - self.lo) / (self.hi - self.lo), 0, 1)
        return self.rect.x + t * self.rect.w

    def _x_to_value(self, x):
        t = clamp((x - self.rect.x) / self.rect.w, 0, 1)
        return self.lo + t * (self.hi - self.lo)

    def handle_event(self, event):
        handle_rect = pygame.Rect(0, 0, 14, 20)
        handle_rect.center = (self._value_to_x(self.get_value()), self.rect.centery)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if handle_rect.collidepoint(event.pos) or self.rect.collidepoint(event.pos):
                self.dragging = True
                self.set_value(self._x_to_value(event.pos[0]))
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.dragging = False
        elif event.type == pygame.MOUSEMOTION and self.dragging:
            self.set_value(self._x_to_value(event.pos[0]))

    def draw(self, surf, font):
        label = font.render(f"{self.label}", True, COL_TEXT_DIM)
        surf.blit(label, (self.rect.x, self.rect.y - 18))
        value = font.render(self.fmt.format(self.get_value()), True, COL_ACCENT)
        surf.blit(value, (self.rect.right - value.get_width(), self.rect.y - 18))

        pygame.draw.rect(surf, (40, 48, 58), self.rect, border_radius=4)
        hx = self._value_to_x(self.get_value())
        fill_rect = pygame.Rect(self.rect.x, self.rect.y, hx - self.rect.x, self.rect.h)
        pygame.draw.rect(surf, COL_ACCENT_DIM, fill_rect, border_radius=4)
        pygame.draw.circle(surf, COL_ACCENT, (int(hx), self.rect.centery), 8)


class Toggle:
    def __init__(self, rect, label, get_value, set_value):
        self.rect = pygame.Rect(rect)
        self.label = label
        self.get_value = get_value
        self.set_value = set_value

    def handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.rect.collidepoint(event.pos):
                self.set_value(not self.get_value())
                return True
        return False

    def draw(self, surf, font):
        on = self.get_value()
        pygame.draw.rect(surf, COL_ACCENT_DIM if on else (40, 48, 58), self.rect, border_radius=10)
        knob_x = self.rect.right - 10 if on else self.rect.x + 10
        pygame.draw.circle(surf, COL_ACCENT if on else COL_TEXT_DIM, (knob_x, self.rect.centery), 8)
        label = font.render(self.label, True, COL_TEXT)
        surf.blit(label, (self.rect.x, self.rect.y - 20))


class Notification:
    def __init__(self, text, kind="info"):
        self.text = text
        self.kind = kind
        self.timer = 2.2

    def update(self, dt):
        self.timer -= dt
        return self.timer > 0


class NotificationQueue:
    def __init__(self):
        self.items: List[Notification] = []

    def push(self, text, kind="info"):
        self.items.append(Notification(text, kind))
        if len(self.items) > 5:
            self.items.pop(0)

    def update(self, dt):
        self.items = [n for n in self.items if n.update(dt)]

    def draw(self, surf, font):
        y = 70
        for n in self.items:
            alpha = clamp(n.timer / 2.2, 0, 1)
            color = {"info": COL_ACCENT, "good": COL_GOOD, "warn": COL_WARN}.get(n.kind, COL_ACCENT)
            txt = font.render(n.text, True, color)
            box = pygame.Rect(0, 0, txt.get_width() + 24, txt.get_height() + 14)
            box.centerx = WINDOW_W // 2
            box.y = y
            bg = pygame.Surface(box.size, pygame.SRCALPHA)
            bg.fill((*COL_PANEL, int(210 * alpha)))
            surf.blit(bg, box.topleft)
            pygame.draw.rect(surf, (*color, int(255 * alpha)), box, width=1, border_radius=6)
            txt.set_alpha(int(255 * alpha))
            surf.blit(txt, (box.x + 12, box.y + 7))
            y += box.h + 8


# ==============================================================================
# 7. WORLD OBJECTS: Cannon / Projectile / Target / Obstacle
# ==============================================================================

class Cannon:
    def __init__(self, x=0.0, y=0.0):
        self.x = x
        self.y = y
        self.angle_deg = 45.0     # 0 = pointing right, positive = up
        self.power = 22.0         # muzzle speed, m/s
        self.barrel_length = 1.6  # meters
        self.selected = False
        self.recoil = 0.0         # visual recoil offset, decays to 0

    def muzzle_pos(self):
        rad = math.radians(self.angle_deg)
        mx = self.x + math.cos(rad) * (self.barrel_length - self.recoil)
        my = self.y + math.sin(rad) * (self.barrel_length - self.recoil)
        return mx, my

    def adjust_angle(self, delta):
        self.angle_deg = clamp(self.angle_deg + delta, -10, 170)

    def adjust_power(self, delta):
        self.power = clamp(self.power + delta, 2.0, 60.0)

    def update(self, dt):
        if self.recoil > 0:
            self.recoil = max(0.0, self.recoil - dt * 3.0)

    def fire_recoil(self):
        self.recoil = 0.35

    def draw(self, surf, cam: Camera):
        sx, sy = cam.world_to_screen(self.x, self.y)
        base_r = max(6, cam.world_len(0.5))
        color = COL_CANNON_SEL if self.selected else COL_CANNON
        pygame.draw.circle(surf, (40, 46, 54), (int(sx), int(sy)), int(base_r) + 3)
        pygame.draw.circle(surf, color, (int(sx), int(sy)), int(base_r))

        rad = math.radians(self.angle_deg)
        length_px = cam.world_len(self.barrel_length - self.recoil)
        ex = sx + math.cos(rad) * length_px
        ey = sy - math.sin(rad) * length_px
        pygame.draw.line(surf, color, (sx, sy), (ex, ey), max(4, int(cam.world_len(0.22))))
        pygame.draw.circle(surf, color, (int(ex), int(ey)), max(3, int(cam.world_len(0.12))))


class Projectile:
    def __init__(self, x, y, vx, vy, mass, radius=0.18):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.ax = 0.0
        self.ay = 0.0
        self.mass = mass
        self.radius = radius
        self.lifetime = 12.0
        self.age = 0.0
        self.active = True
        self.status = "In Air"
        self.trail: List[Tuple[float, float]] = []
        self.max_height = y
        self.launch_x = x
        self.bounces = 0

    def speed(self):
        return math.hypot(self.vx, self.vy)

    def step(self, dt, physics: PhysicsParameters):
        """
        Manual frame-by-frame numerical integration (semi-implicit Euler):

            a = gravity + wind - drag * v          (per unit mass, simplified)
            v += a * dt
            x += v * dt

        This is intentionally simple and stable for a teaching project; a
        stiffer/quadratic drag model could replace the linear term below.
        """
        if not self.active:
            return

        self.ax = physics.wind_x - physics.drag * self.vx
        self.ay = -physics.gravity + physics.wind_y - physics.drag * self.vy

        self.vx += self.ax * dt
        self.vy += self.ay * dt

        self.x += self.vx * dt
        self.y += self.vy * dt

        self.age += dt
        self.max_height = max(self.max_height, self.y)

        self.trail.append((self.x, self.y))
        if len(self.trail) > 40:
            self.trail.pop(0)

        if self.age >= self.lifetime:
            self.active = False
            self.status = "Out of Bounds"

    def draw(self, surf, cam: Camera):
        if len(self.trail) > 1:
            pts = [cam.world_to_screen(px, py) for px, py in self.trail]
            for i in range(1, len(pts)):
                t = i / len(pts)
                col = lerp_color((14, 18, 24), COL_TRAIL, t)
                pygame.draw.line(surf, col, pts[i - 1], pts[i], 2)
        sx, sy = cam.world_to_screen(self.x, self.y)
        r = max(3, int(cam.world_len(self.radius)))
        pygame.draw.circle(surf, COL_PROJECTILE, (int(sx), int(sy)), r)
        pygame.draw.circle(surf, (120, 90, 20), (int(sx), int(sy)), r, width=1)


class Obstacle:
    """A static collider: 'box', 'circle', or 'ground' (a wide flat box)."""

    def __init__(self, kind, x, y, w=1.2, h=1.2, radius=0.6):
        self.kind = kind         # "box" | "circle" | "ground"
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.radius = radius
        self.selected = False

    def rect_world(self):
        return (self.x - self.w / 2, self.y - self.h / 2, self.w, self.h)

    def contains_point(self, px, py):
        if self.kind == "circle":
            return math.hypot(px - self.x, py - self.y) <= self.radius
        x, y, w, h = self.rect_world()
        return x <= px <= x + w and y <= py <= y + h

    def draw(self, surf, cam: Camera):
        edge = COL_CANNON_SEL if self.selected else COL_PANEL_EDGE
        if self.kind == "circle":
            sx, sy = cam.world_to_screen(self.x, self.y)
            r = max(4, int(cam.world_len(self.radius)))
            pygame.draw.circle(surf, COL_CIRCLE_OBS, (int(sx), int(sy)), r)
            pygame.draw.circle(surf, edge, (int(sx), int(sy)), r, width=2)
        else:
            x, y, w, h = self.rect_world()
            sx1, sy1 = cam.world_to_screen(x, y + h)
            sx2, sy2 = cam.world_to_screen(x + w, y)
            rect = pygame.Rect(sx1, sy1, sx2 - sx1, sy2 - sy1)
            color = COL_GROUND if self.kind == "ground" else COL_BOX
            pygame.draw.rect(surf, color, rect)
            pygame.draw.rect(surf, edge, rect, width=2)


class Target:
    def __init__(self, x, y, radius=0.6, score_value=100, moving=False, speed=1.5, range_m=3.0):
        self.x = x
        self.y = y
        self.spawn_x = x
        self.radius = radius
        self.score_value = score_value
        self.moving = moving
        self.speed = speed
        self.range_m = range_m
        self.dir = 1
        self.hit = False
        self.hit_flash = 0.0
        self.selected = False

    def update(self, dt):
        if self.moving and not self.hit:
            self.x += self.speed * self.dir * dt
            if abs(self.x - self.spawn_x) > self.range_m:
                self.dir *= -1
        if self.hit_flash > 0:
            self.hit_flash = max(0.0, self.hit_flash - dt * 2.0)

    def register_hit(self):
        self.hit = True
        self.hit_flash = 1.0

    def contains_point(self, px, py):
        return math.hypot(px - self.x, py - self.y) <= self.radius

    def draw(self, surf, cam: Camera, font):
        sx, sy = cam.world_to_screen(self.x, self.y)
        r = max(4, int(cam.world_len(self.radius)))
        base_col = COL_TARGET_HIT if self.hit else COL_TARGET
        flash_col = lerp_color(base_col, (255, 255, 255), self.hit_flash)
        # simple concentric-ring "target" look
        pygame.draw.circle(surf, flash_col, (int(sx), int(sy)), r)
        pygame.draw.circle(surf, COL_BG, (int(sx), int(sy)), max(2, int(r * 0.66)))
        pygame.draw.circle(surf, flash_col, (int(sx), int(sy)), max(1, int(r * 0.33)))
        edge = COL_CANNON_SEL if self.selected else (20, 24, 30)
        pygame.draw.circle(surf, edge, (int(sx), int(sy)), r, width=2)
        pts = font.render(f"+{self.score_value}", True, COL_TEXT_DIM)
        surf.blit(pts, (sx - pts.get_width() / 2, sy - r - 16))


# ==============================================================================
# 8. COLLISION SYSTEM  (manual, no physics engine)
# ==============================================================================

class CollisionSystem:
    @staticmethod
    def circle_vs_circle(p: Projectile, ox, oy, orad) -> Optional[Tuple[float, float, float]]:
        """Returns (nx, ny, penetration) if colliding, else None."""
        dx = p.x - ox
        dy = p.y - oy
        dist = math.hypot(dx, dy)
        min_dist = p.radius + orad
        if dist < min_dist and dist > 1e-6:
            nx, ny = dx / dist, dy / dist
            return nx, ny, (min_dist - dist)
        if dist <= 1e-6:
            return 0.0, 1.0, min_dist
        return None

    @staticmethod
    def circle_vs_rect(p: Projectile, rx, ry, rw, rh) -> Optional[Tuple[float, float, float]]:
        """Closest-point circle-vs-AABB test. rx,ry = bottom-left corner (world, y-up)."""
        closest_x = clamp(p.x, rx, rx + rw)
        closest_y = clamp(p.y, ry, ry + rh)
        dx = p.x - closest_x
        dy = p.y - closest_y
        dist = math.hypot(dx, dy)
        if dist < p.radius:
            if dist > 1e-6:
                nx, ny = dx / dist, dy / dist
            else:
                # center is inside the rect: push out along the shallowest axis
                left = p.x - rx
                right = rx + rw - p.x
                bottom = p.y - ry
                top = ry + rh - p.y
                m = min(left, right, bottom, top)
                if m == left:
                    nx, ny = -1, 0
                elif m == right:
                    nx, ny = 1, 0
                elif m == bottom:
                    nx, ny = 0, -1
                else:
                    nx, ny = 0, 1
            return nx, ny, (p.radius - dist)
        return None

    @staticmethod
    def resolve_bounce(p: Projectile, nx, ny, penetration, restitution):
        """Reflect velocity about the collision normal and scale by restitution."""
        # push the projectile out of the surface first
        p.x += nx * penetration
        p.y += ny * penetration
        v_dot_n = p.vx * nx + p.vy * ny
        p.vx -= (1 + restitution) * v_dot_n * nx
        p.vy -= (1 + restitution) * v_dot_n * ny
        p.bounces += 1


# ==============================================================================
# 9. TRAJECTORY PREDICTOR
# ==============================================================================

class TrajectoryPredictor:
    @staticmethod
    def predict(cannon: Cannon, physics: PhysicsParameters, steps=90, dt=0.05):
        mx, my = cannon.muzzle_pos()
        rad = math.radians(cannon.angle_deg)
        vx = cannon.power * math.cos(rad)
        vy = cannon.power * math.sin(rad)
        pts = [(mx, my)]
        x, y = mx, my
        for _ in range(steps):
            ax = physics.wind_x - physics.drag * vx
            ay = -physics.gravity + physics.wind_y - physics.drag * vy
            vx += ax * dt
            vy += ay * dt
            x += vx * dt
            y += vy * dt
            pts.append((x, y))
            if y < -2.0:
                break
        return pts


# ==============================================================================
# 10. SAVE / LOAD
# ==============================================================================

class SaveManager:
    @staticmethod
    def save(path, sandbox: "Sandbox"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = {
            "cannon": {
                "x": sandbox.cannon.x, "y": sandbox.cannon.y,
                "angle_deg": sandbox.cannon.angle_deg, "power": sandbox.cannon.power,
            } if sandbox.cannon else None,
            "targets": [
                {"x": t.x, "y": t.y, "radius": t.radius, "score_value": t.score_value,
                 "moving": t.moving, "speed": t.speed, "range_m": t.range_m}
                for t in sandbox.targets
            ],
            "obstacles": [
                {"kind": o.kind, "x": o.x, "y": o.y, "w": o.w, "h": o.h, "radius": o.radius}
                for o in sandbox.obstacles
            ],
            "physics": sandbox.physics.as_dict(),
            "camera": {"offset_x": sandbox.camera.offset_x, "offset_y": sandbox.camera.offset_y,
                       "zoom": sandbox.camera.zoom},
        }
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    @staticmethod
    def load(path, sandbox: "Sandbox") -> bool:
        if not os.path.isfile(path):
            return False
        with open(path, "r") as f:
            data = json.load(f)

        sandbox.cannon = None
        if data.get("cannon"):
            c = data["cannon"]
            sandbox.cannon = Cannon(c["x"], c["y"])
            sandbox.cannon.angle_deg = c["angle_deg"]
            sandbox.cannon.power = c["power"]

        sandbox.targets = [Target(t["x"], t["y"], t["radius"], t["score_value"],
                                   t["moving"], t["speed"], t["range_m"])
                            for t in data.get("targets", [])]
        sandbox.obstacles = [Obstacle(o["kind"], o["x"], o["y"], o["w"], o["h"], o["radius"])
                              for o in data.get("obstacles", [])]

        phys = data.get("physics", {})
        for k, v in phys.items():
            if hasattr(sandbox.physics, k):
                setattr(sandbox.physics, k, v)

        cam = data.get("camera", {})
        sandbox.camera.offset_x = cam.get("offset_x", 0.0)
        sandbox.camera.offset_y = cam.get("offset_y", 0.0)
        sandbox.camera.zoom = cam.get("zoom", 1.0)

        sandbox.projectiles.clear()
        return True


# ==============================================================================
# 11. SANDBOX  (the main gameplay mode)
# ==============================================================================

class Sandbox:
    def __init__(self, game: "Game"):
        self.game = game
        self.font = game.font
        self.font_small = game.font_small
        self.font_big = game.font_big

        self.camera = Camera()
        self.physics = PhysicsParameters()
        self.notifications = NotificationQueue()

        self.cannon: Optional[Cannon] = Cannon(-6.0, 0.6)
        self.targets: List[Target] = [Target(6.0, 1.0)]
        self.obstacles: List[Obstacle] = [Obstacle("box", 2.0, 0.8, 1.0, 1.6)]
        self.projectiles: List[Projectile] = []
        self.particles = []   # simple (x, y, vx, vy, life, color) impact bursts

        self.tool = Tool.SELECT
        self.selected_object = None   # cannon / target / obstacle reference
        self.show_trajectory = True
        self.show_physics_panel = False
        self.score = 0

        self._accumulator = 0.0
        self._panning = False
        self._pan_last = (0, 0)
        self._drag_target = None

        self._build_ui()

    # ---------------------------------------------------------------- UI ----
    def _build_ui(self):
        self.top_buttons: List[Button] = []
        labels = [
            ("Select", Tool.SELECT), ("Cannon", Tool.CANNON), ("Target", Tool.TARGET),
            ("Box", Tool.BOX), ("Circle", Tool.CIRCLE), ("Ground", Tool.GROUND),
            ("Delete", Tool.DELETE),
        ]
        x = 12
        tool_group = []
        for text, tool in labels:
            btn = Button((x, 10, 78, 34), text, self.font_small,
                         on_click=lambda b, t=tool: self._set_tool(t), toggle_group=None)
            tool_group.append(btn)
            x += 84
        for b in tool_group:
            b.toggle_group = tool_group
        tool_group[0].active = True
        self.top_buttons.extend(tool_group)
        self.tool_buttons = tool_group

        x += 14
        self.btn_clear = Button((x, 10, 70, 34), "Clear", self.font_small, on_click=lambda b: self._clear_scene())
        x += 76
        self.btn_save = Button((x, 10, 70, 34), "Save", self.font_small, on_click=lambda b: self._save())
        x += 76
        self.btn_load = Button((x, 10, 70, 34), "Load", self.font_small, on_click=lambda b: self._load())
        x += 76
        self.btn_physics = Button((x, 10, 90, 34), "Physics", self.font_small,
                                   on_click=lambda b: self._toggle_physics_panel())
        x += 96
        self.btn_pause = Button((x, 10, 70, 34), "Pause", self.font_small,
                                 on_click=lambda b: self.game.set_state(GameState.PAUSED))
        self.top_buttons += [self.btn_clear, self.btn_save, self.btn_load, self.btn_physics, self.btn_pause]

        # --- physics modifier panel sliders ---
        panel_x = WINDOW_W // 2 - 190
        panel_y = WINDOW_H // 2 - 190
        self.physics_panel_rect = pygame.Rect(panel_x, panel_y, 380, 380)
        sy = panel_y + 56
        step = 54
        self.physics_sliders = [
            Slider((panel_x + 24, sy + step * 0, 332, 10), "Gravity (m/s^2)", 0.0, 25.0,
                   lambda: self.physics.gravity, lambda v: setattr(self.physics, "gravity", v)),
            Slider((panel_x + 24, sy + step * 1, 332, 10), "Wind X (m/s^2)", -10.0, 10.0,
                   lambda: self.physics.wind_x, lambda v: setattr(self.physics, "wind_x", v)),
            Slider((panel_x + 24, sy + step * 2, 332, 10), "Wind Y (m/s^2)", -10.0, 10.0,
                   lambda: self.physics.wind_y, lambda v: setattr(self.physics, "wind_y", v)),
            Slider((panel_x + 24, sy + step * 3, 332, 10), "Drag", 0.0, 0.5,
                   lambda: self.physics.drag, lambda v: setattr(self.physics, "drag", v), fmt="{:.3f}"),
            Slider((panel_x + 24, sy + step * 4, 332, 10), "Mass (kg)", 0.1, 10.0,
                   lambda: self.physics.mass, lambda v: setattr(self.physics, "mass", v)),
            Slider((panel_x + 24, sy + step * 5, 332, 10), "Restitution", 0.0, 1.0,
                   lambda: self.physics.restitution, lambda v: setattr(self.physics, "restitution", v)),
        ]
        by = panel_y + 380 - 44
        self.physics_panel_buttons = [
            Button((panel_x + 24, by, 100, 30), "Reset", self.font_small,
                   on_click=lambda b: self.physics.reset()),
            Button((panel_x + 140, by, 100, 30), "Close", self.font_small,
                   on_click=lambda b: self._toggle_physics_panel()),
        ]

    def _set_tool(self, tool: Tool):
        self.tool = tool
        self.selected_object = None

    def _toggle_physics_panel(self):
        self.show_physics_panel = not self.show_physics_panel

    def _clear_scene(self):
        self.cannon = None
        self.targets.clear()
        self.obstacles.clear()
        self.projectiles.clear()
        self.selected_object = None
        self.notifications.push("Scene Cleared", "warn")

    def _save(self):
        SaveManager.save(DEFAULT_SAVE_FILE, self)
        self.game.audio.play("save")
        self.notifications.push("Scene Saved", "good")

    def _load(self):
        ok = SaveManager.load(DEFAULT_SAVE_FILE, self)
        self.game.audio.play("load" if ok else "impact")
        self.notifications.push("Scene Loaded" if ok else "No Save Found", "good" if ok else "warn")

    # ------------------------------------------------------------ events ----
    def handle_event(self, event):
        # UI widgets first (so clicks on panels don't fall through to the world)
        for b in self.top_buttons:
            if b.handle_event(event, self.game.audio):
                return
        if self.show_physics_panel:
            for s in self.physics_sliders:
                s.handle_event(event)
            for b in self.physics_panel_buttons:
                if b.handle_event(event, self.game.audio):
                    return
            if event.type == pygame.MOUSEBUTTONDOWN and self.physics_panel_rect.collidepoint(event.pos):
                return  # swallow clicks inside the panel background

        if event.type == pygame.KEYDOWN:
            self._handle_key(event.key)
            return

        if event.type == pygame.MOUSEWHEEL:
            mouse = pygame.mouse.get_pos()
            factor = 1.1 if event.y > 0 else (1 / 1.1)
            self.camera.zoom_at(mouse, factor)
            return

        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 2:
                self._panning = True
                self._pan_last = event.pos
                return
            if event.button == 1 and not self._point_in_ui(event.pos):
                self._handle_world_click(event.pos)
                return

        if event.type == pygame.MOUSEBUTTONUP:
            if event.button == 2:
                self._panning = False
            if event.button == 1:
                self._drag_target = None

        if event.type == pygame.MOUSEMOTION:
            if self._panning:
                lx, ly = self._pan_last
                dx, dy = event.pos[0] - lx, event.pos[1] - ly
                self.camera.pan(dx, dy)
                self._pan_last = event.pos
            elif self._drag_target is not None and self.tool == Tool.SELECT:
                wx, wy = self.camera.screen_to_world(*event.pos)
                self._drag_target.x = wx
                self._drag_target.y = wy

    def _point_in_ui(self, pos):
        if pos[0] < TOPBAR_H or pos[1] < TOPBAR_H:
            pass
        if pos[1] < TOPBAR_H:
            return True
        if pos[0] > WINDOW_W - SIDEBAR_W:
            return True
        if self.show_physics_panel and self.physics_panel_rect.collidepoint(pos):
            return True
        return False

    def _handle_key(self, key):
        if key == pygame.K_ESCAPE:
            self.game.set_state(GameState.PAUSED)
            return
        if key == pygame.K_SPACE:
            self._fire()
        elif key == pygame.K_r:
            self.projectiles.clear()
            self.notifications.push("Simulation Reset", "info")
        elif key == pygame.K_DELETE:
            self._delete_selected()
        elif key == pygame.K_s:
            self._save()
        elif key == pygame.K_l:
            self._load()
        elif key == pygame.K_m:
            self._toggle_physics_panel()
        elif key == pygame.K_t:
            self.show_trajectory = not self.show_trajectory
        elif self.cannon and key == pygame.K_UP:
            self.cannon.adjust_angle(2.0)
        elif self.cannon and key == pygame.K_DOWN:
            self.cannon.adjust_angle(-2.0)
        elif self.cannon and key == pygame.K_RIGHT:
            self.cannon.adjust_power(1.0)
        elif self.cannon and key == pygame.K_LEFT:
            self.cannon.adjust_power(-1.0)

    def _handle_world_click(self, screen_pos):
        wx, wy = self.camera.screen_to_world(*screen_pos)

        if self.tool == Tool.SELECT:
            obj = self._pick_object(wx, wy)
            self._select(obj)
            if obj is not None:
                self._drag_target = obj
            return

        if self.tool == Tool.CANNON:
            if self.cannon is None:
                self.cannon = Cannon(wx, wy)
            else:
                self.cannon.x, self.cannon.y = wx, wy
            self.notifications.push("Cannon Placed", "info")
            return

        if self.tool == Tool.TARGET:
            self.targets.append(Target(wx, wy))
            self.notifications.push("Target Placed", "info")
            return

        if self.tool == Tool.BOX:
            self.obstacles.append(Obstacle("box", wx, wy, 1.2, 1.2))
            self.notifications.push("Box Placed", "info")
            return

        if self.tool == Tool.CIRCLE:
            self.obstacles.append(Obstacle("circle", wx, wy, radius=0.6))
            self.notifications.push("Circle Placed", "info")
            return

        if self.tool == Tool.GROUND:
            self.obstacles.append(Obstacle("ground", wx, max(wy, 0.1), 3.0, 0.4))
            self.notifications.push("Ground Placed", "info")
            return

        if self.tool == Tool.DELETE:
            obj = self._pick_object(wx, wy)
            if obj is not None:
                self._select(obj)
                self._delete_selected()

    def _pick_object(self, wx, wy):
        if self.cannon and math.hypot(wx - self.cannon.x, wy - self.cannon.y) < 0.7:
            return self.cannon
        for t in self.targets:
            if t.contains_point(wx, wy):
                return t
        for o in self.obstacles:
            if o.contains_point(wx, wy):
                return o
        return None

    def _select(self, obj):
        if self.cannon:
            self.cannon.selected = False
        for t in self.targets:
            t.selected = False
        for o in self.obstacles:
            o.selected = False
        self.selected_object = obj
        if obj is not None:
            obj.selected = True

    def _delete_selected(self):
        obj = self.selected_object
        if obj is None:
            return
        if obj is self.cannon:
            self.cannon = None
        elif obj in self.targets:
            self.targets.remove(obj)
        elif obj in self.obstacles:
            self.obstacles.remove(obj)
        self.selected_object = None
        self.notifications.push("Object Deleted", "warn")

    def _fire(self):
        if self.cannon is None:
            self.notifications.push("No Cannon Placed", "warn")
            return
        mx, my = self.cannon.muzzle_pos()
        rad = math.radians(self.cannon.angle_deg)
        vx = self.cannon.power * math.cos(rad)
        vy = self.cannon.power * math.sin(rad)
        p = Projectile(mx, my, vx, vy, self.physics.mass)
        self.projectiles.append(p)
        self.cannon.fire_recoil()
        self.game.audio.play("fire")
        self.notifications.push("Projectile Launched", "info")

    # ------------------------------------------------------------ update ----
    def update(self, dt):
        self.notifications.update(dt)
        if self.cannon:
            self.cannon.update(dt)
        for t in self.targets:
            t.update(dt)

        # fixed-timestep physics integration, scaled by the sim's time_scale
        self._accumulator += dt * self.physics.time_scale
        while self._accumulator >= FIXED_DT:
            self._step_physics(FIXED_DT)
            self._accumulator -= FIXED_DT

        self.particles = [pt for pt in self.particles if self._update_particle(pt, dt)]

    def _update_particle(self, pt, dt):
        pt["life"] -= dt
        pt["x"] += pt["vx"] * dt
        pt["y"] += pt["vy"] * dt
        pt["vy"] -= 4.0 * dt
        return pt["life"] > 0

    def _spawn_burst(self, x, y, color):
        for _ in range(10):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(1.0, 4.0)
            self.particles.append({
                "x": x, "y": y,
                "vx": math.cos(ang) * spd, "vy": math.sin(ang) * spd,
                "life": random.uniform(0.25, 0.6), "color": color,
            })

    def _step_physics(self, dt):
        for p in self.projectiles:
            if not p.active:
                continue
            p.step(dt, self.physics)
            self._check_collisions(p)

    def _check_collisions(self, p: Projectile):
        if not p.active:
            return

        # --- targets ---
        for t in self.targets:
            if t.hit:
                continue
            if math.hypot(p.x - t.x, p.y - t.y) <= (p.radius + t.radius):
                t.register_hit()
                self.score += t.score_value
                p.active = False
                p.status = "Hit Target"
                self._spawn_burst(p.x, p.y, COL_TARGET_HIT)
                self.game.audio.play("target_hit")
                self.notifications.push(f"Target Hit! +{t.score_value}", "good")
                return

        # --- obstacles (box / circle / ground) ---
        for o in self.obstacles:
            hit = None
            if o.kind == "circle":
                hit = CollisionSystem.circle_vs_circle(p, o.x, o.y, o.radius)
            else:
                rx, ry, rw, rh = o.rect_world()
                hit = CollisionSystem.circle_vs_rect(p, rx, ry, rw, rh)
            if hit:
                nx, ny, pen = hit
                CollisionSystem.resolve_bounce(p, nx, ny, pen, self.physics.restitution)
                self._spawn_burst(p.x, p.y, COL_BOX)
                self.game.audio.play("obstacle_hit")
                if p.speed() < 0.6:
                    p.active = False
                    p.status = "Hit Obstacle"
                return

        # --- implicit world ground at y = 0 if no explicit ground placed there ---
        if p.y - p.radius <= 0.0:
            nx, ny, pen = 0.0, 1.0, (p.radius - p.y)
            CollisionSystem.resolve_bounce(p, nx, ny, max(pen, 0.0), self.physics.restitution)
            self._spawn_burst(p.x, 0.0, COL_GROUND)
            self.game.audio.play("impact")
            if p.speed() < 0.6:
                p.active = False
                p.status = "Hit Obstacle"

        # --- out of bounds ---
        if abs(p.x) > 400 or p.y < -20:
            p.active = False
            p.status = "Out of Bounds"

    # ------------------------------------------------------------- draw ----
    def draw(self, surf):
        surf.fill(COL_BG)
        self._draw_grid(surf)
        self._draw_ground_line(surf)

        for o in self.obstacles:
            o.draw(surf, self.camera)
        for t in self.targets:
            t.draw(surf, self.camera, self.font_small)
        if self.cannon and self.show_trajectory and self.tool != Tool.DELETE:
            self._draw_trajectory(surf)
        if self.cannon:
            self.cannon.draw(surf, self.camera)
        for p in self.projectiles:
            p.draw(surf, self.camera)
        self._draw_particles(surf)

        self._draw_topbar(surf)
        self._draw_sidebar(surf)
        if self.show_physics_panel:
            self._draw_physics_panel(surf)
        self.notifications.draw(surf, self.font_small)

    def _draw_grid(self, surf):
        step_m = 2.0
        scale = PPM * self.camera.zoom
        step_px = step_m * scale
        if step_px < 8:
            return
        start_x = ORIGIN_X % step_px - step_px
        x = start_x
        while x < WINDOW_W:
            pygame.draw.line(surf, COL_BG_GRID, (x, TOPBAR_H), (x, WINDOW_H), 1)
            x += step_px
        y = ORIGIN_Y % step_px - step_px
        while y < WINDOW_H:
            pygame.draw.line(surf, COL_BG_GRID, (0, y), (WINDOW_W - SIDEBAR_W, y), 1)
            y += step_px

    def _draw_ground_line(self, surf):
        gx1, gy = self.camera.world_to_screen(-10000, 0)
        gx2, _ = self.camera.world_to_screen(10000, 0)
        rect = pygame.Rect(0, gy, WINDOW_W - SIDEBAR_W, WINDOW_H - gy)
        if rect.h > 0:
            pygame.draw.rect(surf, (18, 22, 20), rect)
        pygame.draw.line(surf, COL_GROUND_EDGE, (0, gy), (WINDOW_W - SIDEBAR_W, gy), 2)

    def _draw_trajectory(self, surf):
        pts = TrajectoryPredictor.predict(self.cannon, self.physics)
        n = len(pts)
        for i, (wx, wy) in enumerate(pts):
            if i % 2 != 0:
                continue
            sx, sy = self.camera.world_to_screen(wx, wy)
            if sx < 0 or sx > WINDOW_W - SIDEBAR_W or sy < TOPBAR_H or sy > WINDOW_H:
                continue
            t = i / max(1, n)
            col = lerp_color(COL_TRAJ_DOT, COL_BG, t * 0.7)
            pygame.draw.circle(surf, col, (int(sx), int(sy)), 2)

    def _draw_particles(self, surf):
        for pt in self.particles:
            sx, sy = self.camera.world_to_screen(pt["x"], pt["y"])
            alpha = clamp(pt["life"] / 0.6, 0, 1)
            r = max(1, int(3 * alpha))
            pygame.draw.circle(surf, pt["color"], (int(sx), int(sy)), r)

    def _draw_topbar(self, surf):
        pygame.draw.rect(surf, COL_PANEL, (0, 0, WINDOW_W, TOPBAR_H))
        pygame.draw.line(surf, COL_PANEL_EDGE, (0, TOPBAR_H), (WINDOW_W, TOPBAR_H), 1)
        for b in self.top_buttons:
            b.draw(surf)
        title = self.font_small.render(f"SANDBOX   |   Score: {self.score}", True, COL_TEXT_DIM)
        surf.blit(title, (WINDOW_W - SIDEBAR_W - title.get_width() - 16, 20))

    def _selected_or_last_projectile(self) -> Optional[Projectile]:
        active = [p for p in self.projectiles if p.active]
        if active:
            return active[-1]
        if self.projectiles:
            return self.projectiles[-1]
        return None

    def _draw_sidebar(self, surf):
        rect = pygame.Rect(WINDOW_W - SIDEBAR_W, 0, SIDEBAR_W, WINDOW_H)
        pygame.draw.rect(surf, COL_PANEL, rect)
        pygame.draw.line(surf, COL_PANEL_EDGE, (rect.x, 0), (rect.x, WINDOW_H), 1)

        y = 16
        x = rect.x + 16

        def header(text):
            nonlocal y
            surf.blit(self.font.render(text, True, COL_ACCENT), (x, y))
            y += 24
            pygame.draw.line(surf, COL_PANEL_EDGE, (x, y), (rect.right - 16, y), 1)
            y += 8

        def line(text, value, color=COL_TEXT):
            nonlocal y
            surf.blit(self.font_small.render(text, True, COL_TEXT_DIM), (x, y))
            v = self.font_small.render(value, True, color)
            surf.blit(v, (rect.right - 16 - v.get_width(), y))
            y += 20

        p = self._selected_or_last_projectile()

        header("PROJECTILE")
        if p:
            line("Position X/Y", f"{p.x:6.2f} / {p.y:6.2f} m")
            line("Velocity X/Y", f"{p.vx:6.2f} / {p.vy:6.2f} m/s")
            line("Speed", f"{p.speed():6.2f} m/s")
            angle = math.degrees(math.atan2(p.vy, p.vx))
            line("Launch Angle", f"{angle:6.1f} deg")
            line("Mass", f"{p.mass:5.2f} kg")
            line("Time Since Launch", f"{p.age:5.2f} s")
        else:
            line("Position X/Y", "-- / --")
            line("Velocity X/Y", "-- / --")
            line("Speed", "--")
            line("Launch Angle", "--")
            line("Mass", f"{self.physics.mass:5.2f} kg")
            line("Time Since Launch", "--")
        y += 6

        header("PHYSICS")
        line("Gravity", f"{self.physics.gravity:5.2f} m/s^2")
        line("Wind", f"{self.physics.wind_x:4.1f}, {self.physics.wind_y:4.1f}")
        line("Drag", f"{self.physics.drag:5.3f}")
        if p:
            line("Acceleration", f"{p.ax:5.2f}, {p.ay:5.2f}")
        else:
            line("Acceleration", "--")
        y += 6

        header("ENERGY")
        if p:
            ke = 0.5 * p.mass * p.speed() ** 2
            pe = p.mass * self.physics.gravity * max(p.y, 0.0)
            line("Kinetic Energy", f"{ke:7.2f} J")
            line("Potential Energy", f"{pe:7.2f} J")
            line("Total Mechanical", f"{ke + pe:7.2f} J")
        else:
            line("Kinetic Energy", "--")
            line("Potential Energy", "--")
            line("Total Mechanical", "--")
        y += 6

        header("TRAJECTORY")
        if p:
            line("Max Height", f"{p.max_height:6.2f} m")
            line("Range", f"{abs(p.x - p.launch_x):6.2f} m")
            line("Flight Time (est.)", f"{p.age:5.2f} s")
        else:
            line("Max Height", "--")
            line("Range", "--")
            line("Flight Time (est.)", "--")
        y += 6

        header("STATUS")
        status = p.status if p else "Ready"
        status_col = {
            "Ready": COL_TEXT_DIM, "In Air": COL_ACCENT, "Hit Target": COL_GOOD,
            "Hit Obstacle": COL_WARN, "Out of Bounds": COL_WARN,
        }.get(status, COL_TEXT)
        line("Simulation", status, status_col)
        line("Cannon Angle", f"{self.cannon.angle_deg:5.1f} deg" if self.cannon else "--")
        line("Cannon Power", f"{self.cannon.power:5.1f} m/s" if self.cannon else "--")

        hint = self.font_small.render("[M] Physics  [T] Trajectory  [S/L] Save/Load", True, COL_TEXT_DIM)
        surf.blit(hint, (x, WINDOW_H - 30))

    def _draw_physics_panel(self, surf):
        overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 140))
        surf.blit(overlay, (0, 0))

        rect = self.physics_panel_rect
        pygame.draw.rect(surf, COL_PANEL, rect, border_radius=10)
        pygame.draw.rect(surf, COL_ACCENT_DIM, rect, width=2, border_radius=10)
        title = self.font.render("PHYSICS MODIFIERS", True, COL_ACCENT)
        surf.blit(title, (rect.x + 24, rect.y + 18))

        for s in self.physics_sliders:
            s.draw(surf, self.font_small)
        for b in self.physics_panel_buttons:
            b.draw(surf)


# ==============================================================================
# 12. MAIN MENU
# ==============================================================================

class MainMenu:
    def __init__(self, game: "Game"):
        self.game = game
        cx = WINDOW_W // 2
        self.buttons = [
            Button((cx - 130, 340, 260, 52), "SESSION START", game.font,
                   on_click=lambda b: game.start_sandbox()),
            Button((cx - 130, 410, 260, 52), "SETTINGS", game.font,
                   on_click=lambda b: game.set_state(GameState.SETTINGS)),
            Button((cx - 130, 480, 260, 52), "EXIT", game.font,
                   on_click=lambda b: game.quit()),
        ]
        self.t = 0.0

    def handle_event(self, event):
        for b in self.buttons:
            b.handle_event(event, self.game.audio)

    def update(self, dt):
        self.t += dt

    def draw(self, surf):
        surf.fill(COL_BG)
        for i in range(0, WINDOW_W, 40):
            pygame.draw.line(surf, COL_BG_GRID, (i, 0), (i, WINDOW_H), 1)
        for j in range(0, WINDOW_H, 40):
            pygame.draw.line(surf, COL_BG_GRID, (0, j), (WINDOW_W, j), 1)

        title = self.game.font_title.render("PROJECTILE STRIKE", True, COL_ACCENT)
        bob = math.sin(self.t * 1.6) * 4
        surf.blit(title, title.get_rect(center=(WINDOW_W // 2, 200 + bob)))
        sub = self.game.font_small.render("physics sandbox // trajectory laboratory", True, COL_TEXT_DIM)
        surf.blit(sub, sub.get_rect(center=(WINDOW_W // 2, 250)))

        for b in self.buttons:
            b.draw(surf)

        foot = self.game.font_small.render("v1.0  -  python + pygame", True, COL_TEXT_DIM)
        surf.blit(foot, (16, WINDOW_H - 26))


# ==============================================================================
# 13. SETTINGS MENU
# ==============================================================================

class SettingsMenu:
    def __init__(self, game: "Game"):
        self.game = game
        s = game.settings
        cx = WINDOW_W // 2
        left = cx - 220

        self.toggles = [
            Toggle((left, 170, 40, 20), "Fullscreen", lambda: s.fullscreen, self._set_fullscreen),
            Toggle((left, 230, 40, 20), "VSync", lambda: s.vsync, lambda v: setattr(s, "vsync", v)),
            Toggle((left + 260, 170, 40, 20), "Mute All", lambda: s.muted, self._set_muted),
        ]
        self.sliders = [
            Slider((left, 320, 200, 10), "Brightness", 0.5, 1.5, lambda: s.brightness,
                   lambda v: setattr(s, "brightness", v)),
            Slider((left, 380, 200, 10), "Master Volume", 0.0, 1.0, lambda: s.master_volume,
                   self._set_master),
            Slider((left, 440, 200, 10), "Music Volume", 0.0, 1.0, lambda: s.music_volume,
                   self._set_music),
            Slider((left + 260, 380, 200, 10), "SFX Volume", 0.0, 1.0, lambda: s.sfx_volume,
                   lambda v: setattr(s, "sfx_volume", v)),
        ]
        self.buttons = [
            Button((left, 540, 120, 40), "APPLY", game.font_small, on_click=lambda b: self._apply()),
            Button((left + 140, 540, 180, 40), "RESET TO DEFAULT", game.font_small,
                    on_click=lambda b: s.reset()),
            Button((left + 340, 540, 120, 40), "BACK", game.font_small,
                    on_click=lambda b: game.set_state(GameState.MAIN_MENU)),
        ]

    def _set_fullscreen(self, v):
        self.game.settings.fullscreen = v
        self.game.apply_display_settings()

    def _set_muted(self, v):
        self.game.settings.muted = v
        self.game.audio.apply_volume()

    def _set_master(self, v):
        self.game.settings.master_volume = v
        self.game.audio.apply_volume()

    def _set_music(self, v):
        self.game.settings.music_volume = v
        self.game.audio.apply_volume()

    def _apply(self):
        self.game.apply_display_settings()
        self.game.audio.apply_volume()

    def handle_event(self, event):
        for t in self.toggles:
            t.handle_event(event)
        for s in self.sliders:
            s.handle_event(event)
        for b in self.buttons:
            b.handle_event(event, self.game.audio)

    def update(self, dt):
        pass

    def draw(self, surf):
        surf.fill(COL_BG)
        title = self.game.font.render("SETTINGS", True, COL_ACCENT)
        surf.blit(title, (WINDOW_W // 2 - title.get_width() // 2, 70))

        cx = WINDOW_W // 2
        left = cx - 220
        section = self.game.font_small
        surf.blit(section.render("DISPLAY", True, COL_TEXT_DIM), (left, 140))
        surf.blit(section.render("AUDIO", True, COL_TEXT_DIM), (left, 300))
        surf.blit(section.render("CONTROLS", True, COL_TEXT_DIM), (left, 490))

        controls_text = [
            "Mouse: select / place / drag        Wheel: zoom        Mid-drag: pan",
            "UP/DOWN: angle   LEFT/RIGHT: power   SPACE: fire   R: reset",
            "DELETE: remove   S: save   L: load   M: physics panel   ESC: pause",
        ]
        cy = 512
        for line in controls_text:
            txt = self.game.font_small.render(line, True, COL_TEXT)
            surf.blit(txt, (left, cy))
            cy += 20

        for t in self.toggles:
            t.draw(surf, self.game.font_small)
        for s in self.sliders:
            s.draw(surf, self.game.font_small)
        for b in self.buttons:
            b.draw(surf)


# ==============================================================================
# 14. PAUSE OVERLAY (drawn on top of a frozen sandbox)
# ==============================================================================

class PauseOverlay:
    def __init__(self, game: "Game"):
        self.game = game
        cx, cy = WINDOW_W // 2, WINDOW_H // 2
        self.buttons = [
            Button((cx - 110, cy - 20, 220, 46), "RESUME", game.font_small,
                   on_click=lambda b: game.set_state(GameState.SANDBOX)),
            Button((cx - 110, cy + 36, 220, 46), "SETTINGS", game.font_small,
                   on_click=lambda b: game.set_state(GameState.SETTINGS)),
            Button((cx - 110, cy + 92, 220, 46), "MAIN MENU", game.font_small,
                   on_click=lambda b: game.set_state(GameState.MAIN_MENU)),
        ]

    def handle_event(self, event):
        for b in self.buttons:
            b.handle_event(event, self.game.audio)

    def draw(self, surf):
        self.game.sandbox.draw(surf)
        overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 160))
        surf.blit(overlay, (0, 0))
        title = self.game.font.render("PAUSED", True, COL_ACCENT)
        surf.blit(title, title.get_rect(center=(WINDOW_W // 2, WINDOW_H // 2 - 90)))
        for b in self.buttons:
            b.draw(surf)


# ==============================================================================
# 15. GAME  (top-level orchestrator)
# ==============================================================================

class Game:
    def __init__(self):
        pygame.init()
        self.settings = Settings()
        self.screen = pygame.display.set_mode((WINDOW_W, WINDOW_H))
        pygame.display.set_caption("Projectile Strike")
        self.clock = pygame.time.Clock()

        self.font_small = self._font(16)
        self.font = self._font(22)
        self.font_big = self._font(30)
        self.font_title = self._font(56, bold=True)

        self.audio = AudioManager(self.settings)

        self.main_menu = MainMenu(self)
        self.settings_menu = SettingsMenu(self)
        self.sandbox = Sandbox(self)
        self.pause_overlay = PauseOverlay(self)

        self.state = GameState.MAIN_MENU
        self.running = True

    def _font(self, size, bold=False):
        f = pygame.font.SysFont("consolas,couriernew,monospace", size, bold=bold)
        return f

    def apply_display_settings(self):
        flags = pygame.FULLSCREEN if self.settings.fullscreen else 0
        self.screen = pygame.display.set_mode((WINDOW_W, WINDOW_H), flags,
                                                vsync=1 if self.settings.vsync else 0)

    def start_sandbox(self):
        self.set_state(GameState.SANDBOX)

    def set_state(self, state: GameState):
        self.state = state

    def quit(self):
        self.running = False

    def run(self):
        while self.running:
            dt = min(self.clock.tick(FPS) / 1000.0, MAX_FRAME_TIME)
            self._handle_events()
            self._update(dt)
            self._draw()
        pygame.quit()
        sys.exit(0)

    def _handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
                return
            if self.state == GameState.MAIN_MENU:
                self.main_menu.handle_event(event)
            elif self.state == GameState.SETTINGS:
                self.settings_menu.handle_event(event)
            elif self.state == GameState.SANDBOX:
                self.sandbox.handle_event(event)
            elif self.state == GameState.PAUSED:
                self.pause_overlay.handle_event(event)

    def _update(self, dt):
        if self.state == GameState.MAIN_MENU:
            self.main_menu.update(dt)
        elif self.state == GameState.SETTINGS:
            self.settings_menu.update(dt)
        elif self.state == GameState.SANDBOX:
            self.sandbox.update(dt)

    def _draw(self):
        if self.state == GameState.MAIN_MENU:
            self.main_menu.draw(self.screen)
        elif self.state == GameState.SETTINGS:
            self.settings_menu.draw(self.screen)
        elif self.state == GameState.SANDBOX:
            self.sandbox.draw(self.screen)
        elif self.state == GameState.PAUSED:
            self.pause_overlay.draw(self.screen)

        self._apply_brightness_overlay()
        pygame.display.flip()

    def _apply_brightness_overlay(self):
        b = self.settings.brightness
        if abs(b - 1.0) < 1e-3:
            return
        overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
        if b < 1.0:
            alpha = int((1.0 - b) * 255)
            overlay.fill((0, 0, 0, clamp(alpha, 0, 255)))
        else:
            alpha = int((b - 1.0) * 255)
            overlay.fill((255, 255, 255, clamp(alpha, 0, 120)))
        self.screen.blit(overlay, (0, 0))


# ==============================================================================
# MAIN
# ==============================================================================

if __name__ == "__main__":
    Game().run()
