# Filesystem probe summary

Results directory: `m0-local`

| label | fstype | 1 no-replace onto existing | 2 free name | 3 case | 4 inode stability | 5 names | 6 dir fsync | 7 volume id |
|---|---|---|---|---|---|---|---|---|
| btrfs-home | btrfs | pass (file=EEXIST, dir=EEXIST, hardlink=EEXIST, symlink=EEXIST) | pass | sensitive, flags 0x00000000, direct case-only rename OK(0) | - | name_max=255; rejected: len256_bytes(ENAMETOOLONG), len255_chars_multibyte(ENAMETOOLONG); altered: none | pass | uuid=4a1c5707-a2ae-4192-80db-e3f091e9a0a0 fsid=3347e033cac7b4f7 |
| tmpfs | tmpfs | pass (file=EEXIST, dir=EEXIST, hardlink=EEXIST, symlink=EEXIST) | pass | sensitive, flags 0x00000000, direct case-only rename OK(0) | - | name_max=255; rejected: len256_bytes(ENAMETOOLONG), len255_chars_multibyte(ENAMETOOLONG); altered: none | pass | uuid=None fsid=1a4c8347209c1d2b |
