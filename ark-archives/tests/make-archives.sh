#!/usr/bin/env bash
# make-archives.sh DIR: creates the test archives (password "secret" unless the name says otherwise)
set -eu; Z=$(command -v 7z); mkdir -p "$1"; cd "$1"; rm -rf src arc; mkdir -p "src/sub dir" arc
cat /usr/include/std*.h > src/a.txt; head -c 400000 /usr/bin/bash > "src/sub dir/b.bin"; echo "ünï" > "src/sub dir/näme.txt"
mk() { local o=$1; shift; "$Z" a -bso0 -bsp0 "$@" "arc/$o" src; }
mk plain.7z -t7z;                       mk plain.zip -tzip
mk plain-deflate64.zip -tzip -mm=Deflate64;  mk plain-ppmd.zip -tzip -mm=PPMd
mk pw-lzma2.7z -t7z -psecret;           mk pw-zstd.7z -t7z -m0=zstd -psecret
mk pw-hidden-names.7z -t7z -psecret -mhe=on; mk pw-hidden-names-zstd.7z -t7z -m0=zstd -psecret -mhe=on
mk pw-zipcrypto.zip -tzip -psecret -mem=ZipCrypto; mk pw-aes.zip -tzip -psecret -mem=AES256
mk pw-aes-zstd.zip -tzip -mm=zstd -psecret -mem=AES256; mk pw-aes-lzma.zip -tzip -mm=LZMA -psecret -mem=AES256
mk pw-aes-deflate64.zip -tzip -mm=Deflate64 -psecret -mem=AES256; mk pw-aes-ppmd.zip -tzip -mm=PPMd -psecret -mem=AES256
mk pw-split.7z -t7z -psecret -v100k;    mk pw-hidden-split.7z -t7z -psecret -mhe=on -v100k; mk pw-split.zip -tzip -psecret -mem=AES256 -v100k
echo "Wrong password list" > "src/my Wrong password notes.txt"; mkdir -p odd; cp -r src odd/; "$Z" a -bso0 -bsp0 -t7z -psecret arc/odd-name.7z ./odd/src; rm "src/my Wrong password notes.txt"
# Damaged on purpose, and a password archive that is only stored (no compression)
for a in plain.7z pw-lzma2.7z; do cp arc/$a "arc/damaged-$a"; printf 'XXXXXXXXXXXXXXXX' | dd of="arc/damaged-$a" bs=1 seek=60000 conv=notrunc status=none; done
mk pw-stored.7z -t7z -m0=Copy -psecret; mk pw-stored.zip -tzip -mm=Copy -psecret -mem=AES256
