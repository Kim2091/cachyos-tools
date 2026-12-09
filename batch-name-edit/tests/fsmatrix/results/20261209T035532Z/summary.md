# Filesystem probe summary

Results directory: `20261209T035532Z`

| label | fstype | 1 no-replace onto existing | 2 free name | 3 case | 4 inode stability | 5 names | 6 dir fsync | 7 volume id |
|---|---|---|---|---|---|---|---|---|

## End-to-end (M6)

| label | phase | result | tests |
|---|---|---|---|
| btrfs | main | pass | 12 run, 0 failed |
| btrfs | post-remount | pass | 1 run, 0 failed |
| btrfs | prep-remount | pass | 1 run, 0 failed |
| exfat | main | FAIL (exit 1) | 11 run, 1 failed |
| exfat | post-remount | pass | 1 run, 0 failed |
| exfat | prep-remount | pass | 1 run, 0 failed |
| ext4-casefold | main | pass | 12 run, 0 failed |
| ext4-casefold | post-remount | pass | 1 run, 0 failed |
| ext4-casefold | prep-remount | pass | 1 run, 0 failed |
| ext4 | immutable-check | pass | 1 run, 0 failed |
| ext4 | immutable-setup | pass | 1 run, 0 failed |
| ext4 | main | pass | 12 run, 0 failed |
| ext4 | post-remount | pass | 1 run, 0 failed |
| ext4 | prep-remount | pass | 1 run, 0 failed |
| f2fs | main | pass | 12 run, 0 failed |
| f2fs | post-remount | pass | 1 run, 0 failed |
| f2fs | prep-remount | pass | 1 run, 0 failed |
| ntfs3 | main | pass | 12 run, 0 failed |
| ntfs3 | post-remount | pass | 1 run, 0 failed |
| ntfs3 | prep-remount | pass | 1 run, 0 failed |
| vfat-A | main | FAIL (exit 1) | 11 run, 1 failed |
| vfat-A | post-remount | pass | 1 run, 0 failed |
| vfat-A | post-rightvol | pass | 1 run, 0 failed |
| vfat-A | post-wrongvol | pass | 1 run, 0 failed |
| vfat-A | prep-remount | pass | 1 run, 0 failed |
| vfat-A | prep-wrongvol | pass | 1 run, 0 failed |
| xfs | main | pass | 12 run, 0 failed |
| xfs | post-remount | pass | 1 run, 0 failed |
| xfs | prep-remount | pass | 1 run, 0 failed |
