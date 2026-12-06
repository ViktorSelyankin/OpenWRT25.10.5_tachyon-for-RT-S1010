#!/usr/bin/env bash
set -euo pipefail

binary=${1:?ELF binary required}
header=$(LC_ALL=C readelf -h "$binary")
attributes=$(LC_ALL=C readelf -A "$binary")
segments=$(LC_ALL=C readelf -l "$binary")
printf '%s\n%s\n' "$header" "$attributes"
grep -q 'Class:.*ELF32' <<< "$header"
grep -q 'Data:.*little endian' <<< "$header"
grep -q 'Machine:.*MIPS' <<< "$header"
grep -Eq 'Flags:.*\bo32\b.*\bmips32r2\b' <<< "$header"
grep -q 'ISA: MIPS32r2' <<< "$attributes"
grep -q 'FP ABI: Soft float' <<< "$attributes"
if grep -q 'INTERP' <<< "$segments"; then
    echo "$binary requires a dynamic interpreter" >&2
    exit 1
fi
