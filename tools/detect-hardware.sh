#!/usr/bin/env bash
# CPU / RAM / GPU / pilote -> recommande un profil. --json : sortie machine pour le runner.
# Ce qui n'est pas détecté reste null, jamais deviné.
set -u
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

cpu=$(sed -n 's/^model name[[:space:]]*: //p' /proc/cpuinfo 2>/dev/null | head -1)
[ -n "$cpu" ] || cpu=$(LC_ALL=C lscpu 2>/dev/null | sed -n 's/^Model name:[[:space:]]*//p' | head -1)
ram_gb=$(awk '/^MemTotal:/ {printf "%.1f", $2/1048576}' /proc/meminfo 2>/dev/null)
os=$(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-Linux} (noyau $(uname -r))")

vendors=() names=() vrams=() drivers=()
if command -v nvidia-smi >/dev/null; then
  while IFS=, read -r name mem drv; do
    [[ $mem =~ [0-9] ]] || continue
    vendors+=(nvidia) names+=("$(echo $name)") drivers+=("NVIDIA $(echo $drv)")
    vrams+=("$(awk -v m="$mem" 'BEGIN {printf "%.1f", m/1024}')")
  done < <(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits 2>/dev/null)
fi
mesa=$(vulkaninfo --summary 2>/dev/null | sed -n 's/^[[:space:]]*driverInfo[[:space:]]*= //p' | head -1)
for dev in /sys/class/drm/card[0-9]*/device; do
  [ "$(cat "$dev/vendor" 2>/dev/null)" = 0x1002 ] || continue
  bytes=$(cat "$dev/mem_info_vram_total" 2>/dev/null) || continue
  slot=$(basename "$(readlink -f "$dev")")
  name=$(cat "$dev/product_name" 2>/dev/null)
  [ -n "$name" ] || name=$(lspci -s "$slot" 2>/dev/null | sed 's/^[^:]*:[^:]*: //; s/^.*controller: //')
  vendors+=(amd) names+=("${name:-GPU AMD $(cat "$dev/device")}")
  vrams+=("$(awk -v b="$bytes" 'BEGIN {printf "%.1f", b/1073741824}')")
  drivers+=("${mesa:-amdgpu, noyau $(uname -r)}")
done

esc() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
str() { if [ -n "$1" ]; then printf '"%s"' "$(esc "$1")"; else printf null; fi; }

if [ "${1:-}" = --json ]; then
  printf '{"os": %s, "cpu": %s, "ram_gb": %s, "gpus": [' "$(str "$os")" "$(str "$cpu")" "${ram_gb:-null}"
  for i in "${!names[@]}"; do
    [ "$i" = 0 ] || printf ', '
    printf '{"name": %s, "vram_gb": %s, "driver": %s}' "$(str "${names[$i]}")" "${vrams[$i]:-null}" "$(str "${drivers[$i]}")"
  done
  printf ']}\n'
  exit 0
fi

echo "OS   : $os"
echo "CPU  : ${cpu:-non détecté}"
echo "RAM  : ${ram_gb:-?} Gio"
best=0 dirs=(cpu-only-edge)
for i in "${!names[@]}"; do
  echo "GPU  : ${names[$i]}, ${vrams[$i]} Gio, ${drivers[$i]}"
  # le GPU le plus doté décide : un iGPU ne doit pas masquer la carte dédiée
  if awk -v a="${vrams[$i]}" -v b="$best" 'BEGIN {exit !(a > b && a >= 4)}'; then
    best=${vrams[$i]}
    [ "${vendors[$i]}" = nvidia ] && dirs=(nvidia-cuda) || dirs=(hybrid-amd-vulkan hybrid-amd-rocm)
  fi
done
[ ${#names[@]} -gt 0 ] || echo "GPU  : aucun GPU AMD ou NVIDIA détecté"

echo
echo "Famille recommandée : ${dirs[*]/#/profiles/}"
found=0
for d in "${dirs[@]}"; do for p in "$root/profiles/$d"/*.yaml; do
  [ -e "$p" ] || continue
  vram=$(sed -n 's/^  vram_gb:[[:space:]]*\([0-9.]*\).*/\1/p' "$p" | head -1)
  ram=$(sed -n 's/^  ram_gb:[[:space:]]*\([0-9.]*\).*/\1/p' "$p" | head -1)
  # 10 % de tolérance : la mémoire visible est toujours inférieure à la mémoire vendue
  if awk -v v="$best" -v wv="$vram" -v r="${ram_gb:-0}" -v wr="$ram" 'BEGIN {exit !(v >= wv*0.9 && r >= wr*0.9)}'; then
    echo "  -> ${p#"$root"/}"
    found=1
  else
    echo "     ${p#"$root"/} (demande $vram Go de VRAM et $ram Go de RAM)"
  fi
done; done
[ $found = 1 ] || echo "  Aucun profil adapté pour l'instant : voir « Ajouter un profil » dans le README."
