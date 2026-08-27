# 🚀 PROJECTILE STRIKE

A 2D physics-based sandbox and artillery simulation built with **Python** and **Pygame**, && **C++** and **SFML**.

Projectile Strike allows players to create their own physics experiments, modify environmental conditions, fire projectiles, observe collisions, and analyze real-time physics telemetry.

> **Create → Modify → Simulate → Fire → Analyze**

---

## 🎮 Project Overview

Projectile Strike is not a traditional level-based game.

Instead, it is a customizable **physics sandbox** where the player can build different scenarios and experiment with projectile motion.

Players can:

- Place and move a cannon
- Create targets
- Add box and circular obstacles
- Create ground surfaces
- Adjust launch angle and power
- Modify gravity and environmental conditions
- Simulate projectile motion
- Predict trajectories before firing
- Detect collisions
- Analyze real-time physics data
- Save and load custom sandbox scenes

The project combines elements of:

- 🎯 Artillery games
- 🧪 Physics simulations
- 🛠️ Level editors
- 🎮 2D sandbox games

---

# ✨ Features

## 🏠 Main Menu

The game includes a main menu with:

- **Session Start**
- **Tutorial**
- **Settings**
- **Exit**

The menu provides an entry point for starting the sandbox, learning the controls, and changing settings.

---

## 📖 Tutorial System

A built-in tutorial explains how the game works.

Topics include:

- Creating a sandbox
- Using the cannon
- Projectile physics
- Physics modifiers
- Collision detection
- Telemetry
- Trajectory prediction
- Save and load functionality

This makes the project easier to demonstrate and understand.

---

# 🧪 Physics Sandbox

Projectile Strike does not use fixed levels.

The player creates their own experiment.

Available editor tools include:

- **SELECT**
- **CANNON**
- **TARGET**
- **BOX**
- **CIRCLE**
- **GROUND**
- **DELETE**
- **CLEAR**

Objects can be placed and modified directly in the sandbox.

---

# 🔫 Cannon System

The cannon supports:

- Adjustable position
- Adjustable launch angle
- Adjustable launch power
- Rotating barrel
- Projectile spawn position
- Recoil effect

### Cannon Controls

| Key | Action |
|---|---|
| `UP` | Increase launch angle |
| `DOWN` | Decrease launch angle |
| `RIGHT` | Increase power |
| `LEFT` | Decrease power |
| `SPACE` | Fire projectile |
| `R` | Reset simulation |

---

# ⚡ Projectile Physics

The projectile physics are implemented manually.

No external physics engine is used.

The simulation updates projectile movement frame-by-frame using numerical integration.

### Velocity

The initial velocity is calculated using the launch angle.

```text```
vx = velocity × cos(angle)

vy = velocity × sin(angle)

# 📸 Screenshots

## Main Menu

![Main Menu](MainMenu.png)

## Physics Sandbox

![Sandbox](Physics.png)

## Projectile Simulation

![Projectile Physics](GamePlay.png)
