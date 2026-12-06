# GPU Launcher

A small GTK4 app for Linux that runs a program on the GPU you pick, for
example the integrated GPU instead of the discrete one.

![GPU Launcher](../screenshots/gpu-launcher.png)

Each graphics API chooses its GPU separately, so GPU Launcher sets the
environment variables for all of them:

| API | Integrated (Mesa) GPU | NVIDIA GPU |
|---|---|---|
| Vulkan | `MESA_VK_DEVICE_SELECT`, `VK_LOADER_DRIVERS_SELECT` | `__VK_LAYER_NV_optimus`, `VK_LOADER_DRIVERS_SELECT` |
| OpenGL / EGL | `DRI_PRIME`, `__GLX_VENDOR_LIBRARY_NAME=mesa`, `__EGL_VENDOR_LIBRARY_FILENAMES` | `__NV_PRIME_RENDER_OFFLOAD`, `__GLX_VENDOR_LIBRARY_NAME=nvidia`, `__EGL_VENDOR_LIBRARY_FILENAMES` |
| CUDA | `CUDA_VISIBLE_DEVICES=` (hides the NVIDIA GPU) | — |
| DXVK | `DXVK_FILTER_DEVICE_NAME` | `DXVK_FILTER_DEVICE_NAME` |

## Features

- Pick an installed app, browse for a program, or type a command.
- **Test** shows which GPU Vulkan and OpenGL would use with the current settings.
- Save programs to a list for one-click launching.
- **Add to app menu** creates a menu entry that always runs the program on that GPU.
- Copy the settings as a shell command or as Steam launch options.
- Flatpak apps get the variables through `flatpak run --env=…`.
- `gpu-launcher --run NAME` launches a saved entry without opening the window.

## Requirements

Python 3.10+, PyGObject, GTK 4 and libadwaita 1.5+:

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita
```

Optional:
- `pciutils` (`lspci`) for better GPU names
- `vulkan-tools` (`vulkaninfo`) and `mesa-utils` (`eglinfo`) for DXVK device
  names and the Test button

## Install

From the top folder of this repo:

```sh
./install.sh gpu-launcher      # installs for your user, into ~/.local
./uninstall.sh gpu-launcher    # removes it again
```

## Files

- Saved programs: `~/.config/gpu-launcher/profiles.json`
- Menu entries it creates: `~/.local/share/applications/gpu-launcher-*.desktop`
