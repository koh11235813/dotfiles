#!/bin/bash
# waybar custom module (continuous mode): amdgpu_top prints one JSON sample per
# period, and jq turns each into one waybar JSON line with a Pango-markup tooltip.
# Why not interval mode: spawning amdgpu_top every 2 s costs about 3x the CPU of
# one long-running process.
# Why --no-pc: the tooltip does not show the GRBM counters, and amdgpu_top notes
# that sampling them alone shows up as about 2% GFX load on RDNA 4.
# Why "class" and not config "states": waybar's custom module never applies
# "states", so the warning/critical thresholds live here.

amdgpu_top -J --no-pc -s 2000 | jq -c --unbuffered '
  .devices[0] as $d
  | $d.Sensors as $s
  | $d.gpu_activity.GFX.value as $gfx
  | {
      text: "gpu: \($gfx)%",
      percentage: $gfx,
      class: (if $gfx >= 95 then "critical" elif $gfx >= 85 then "warning" else "" end),
      tooltip: ([
        "<b>\($d.Info.DeviceName)</b>",
        "GFX \($gfx)%  Memory \($d.gpu_activity.Memory.value)%  Media \($d.gpu_activity.MediaEngine.value)%",
        "VRAM \($d.VRAM["Total VRAM Usage"].value) / \($d.VRAM["Total VRAM"].value) MiB",
        "GTT  \($d.VRAM["Total GTT Usage"].value) / \($d.VRAM["Total GTT"].value) MiB",
        "SCLK \($s.GFX_SCLK.value) MHz  MCLK \($s.GFX_MCLK.value) MHz",
        "Temp edge \($s["Edge Temperature"].value)°C  junction \($s["Junction Temperature"].value)°C  mem \($s["Memory Temperature"].value)°C",
        "Power \($s["Average Power"].value) / \($d.Info["Power Cap"].current) W  Fan \($s.Fan.value) RPM",
        "",
        "<b>Processes (VRAM)</b>",
        ([$d.fdinfo[].usage] | sort_by(.usage.VRAM.value) | reverse | .[:5][]
          | "\(.name | @html)  \(.usage.VRAM.value) MiB  GFX \(.usage.GFX.value)%")
      ] | join("\n"))
    }
'
