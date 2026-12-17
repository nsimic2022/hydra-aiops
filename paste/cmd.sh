#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Extends the root disk to use the new space from vCenter (100 → 200 GB).
# OPIS: 1) rescans the disk  2) grows the partition (growpart)  3) LVM: pvresize +
# OPIS: lvextend  4) grows the filesystem (ext4/xfs) — online, Hydra keeps running.
# OPIS: Shows df before and after. Stops without changes if anything is unexpected.

set -euo pipefail
echo "== Before =="; df -h /; echo

# 1) Linux mora da vidi novu veličinu diska
for r in /sys/class/block/*/device/rescan; do [[ -w "$r" ]] && echo 1 > "$r"; done
sleep 2

src="$(findmnt -no SOURCE /)"; fstype="$(findmnt -no FSTYPE /)"
echo "Root: ${src} (${fstype})"
lvm=0; part="${src}"
if lvs "${src}" >/dev/null 2>&1; then
  lvm=1
  vg="$(lvs --noheadings -o vg_name "${src}" | xargs)"
  mapfile -t pvs_ < <(pvs --noheadings -o pv_name --select "vg_name=${vg}" | xargs -n1)
  [[ "${#pvs_[@]}" -eq 1 ]] || { echo "VG ${vg} has ${#pvs_[@]} disks — stopping, do it manually."; exit 1; }
  part="${pvs_[0]}"
  echo "LVM: VG ${vg}, PV ${part}"
fi

disk="/dev/$(lsblk -no PKNAME "${part}" | head -1)"
num="$(cat "/sys/class/block/$(basename "${part}")/partition" 2>/dev/null || true)"
[[ -n "${num}" && "${disk}" != "/dev/" ]] || { echo "Cannot find partition number for ${part} — stopping."; exit 1; }
[[ "${num}" -lt 5 ]] || { echo "${part} is a logical partition (MBR) — stopping, do it manually."; exit 1; }
echo "Disk: ${disk} ($(lsblk -dno SIZE "${disk}")), partition ${num}"
command -v growpart >/dev/null || { echo "growpart is missing (package cloud-guest-utils) — tell Claude, nothing was changed."; exit 1; }
echo

# 2) particija
echo "== growpart ${disk} ${num} =="
growpart "${disk}" "${num}" || { rc=$?; [[ $rc -eq 1 ]] && echo "(partition already uses the whole disk)" || exit $rc; }

# 3) LVM
if [[ "${lvm}" -eq 1 ]]; then
  echo "== pvresize ${part} =="; pvresize "${part}"
  echo "== lvextend ${src} (+100% free, with filesystem) =="
  if [[ "$(vgs --noheadings -o vg_free --units b --nosuffix "${vg}" | xargs)" -gt 0 ]]; then
    lvextend -r -l +100%FREE "${src}"
  else
    echo "(no free space in VG)"
  fi
else
  # 4) fajl sistem bez LVM-a
  case "${fstype}" in
    ext4|ext3) resize2fs "${src}" ;;
    xfs) xfs_growfs / ;;
    *) echo "Filesystem ${fstype} — stopping."; exit 1 ;;
  esac
fi
echo
echo "== After =="; df -h /
