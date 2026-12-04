# Tachyon S1010 — first candidate build patch

This patch adds a separate OpenWrt 25.12.6 firmware workflow to a fork of
`Dushnilin/tachyon`. It does not modify the upstream routing engine or delete
any Tachyon routing/list functionality.

## Important platform decision

Use OpenWrt **25.12.6**, not 23.05. OpenWrt 23.05 is end-of-life; the official
25.12.6 downloads contain a `rostelecom_s1010` factory image for
`ramips/mt7620`. Tachyon 2.0 supports OpenWrt 25.x and APK packages.

Official support evidence:
- Firmware Selector: https://firmware-selector.openwrt.org/?id=rostelecom_s1010&target=ramips%2Fmt7620&version=25.12.6
- Device image index: https://downloads.openwrt.org/releases/25.12.6/targets/ramips/mt7620/
- Tachyon source: https://github.com/Dushnilin/tachyon
- Tachyon Core releases: https://github.com/Dushnilin/tachyon-core/releases

## What the workflow does

1. Builds the official Tachyon **Light** edition for `mipsel-unknown-linux-musl`
   using the MIPS32r2 soft-float toolchain settings from Tachyon's own CI.
2. Downloads the official MIPSEL `tachyon-core` release and verifies its
   SHA256SUMS entry.
3. Verifies ELF32, little-endian, MIPS architecture before packaging.
4. Downloads the official OpenWrt 25.12.6 ImageBuilder for `ramips/mt7620`.
5. Installs the Tachyon APK into the image and includes `tachyon-core`.
6. Retains the standard OpenWrt S1010 profile packages and adds:
   LuCI, Russian base translation, firewall UI, TUN, nftables TProxy/socket/fib,
   and MT76x2 radio support.
7. Produces factory, sysupgrade and recovery artifacts where ImageBuilder
   provides them, plus hashes and build provenance.

No `amneziawg.ko`, `wireguard.ko`, `ipset`, or separate WireGuard client is
added. Tachyon Core implements AmneziaWG itself; the kernel TUN device is
included for its userspace L3/TUN datapath. The nftables TProxy modules are
included for selective transparent routing.

## Apply the patch

1. In GitHub, create a fork of `https://github.com/Dushnilin/tachyon`.
2. In your fork, create a branch named `s1010`.
3. Extract this patch into the repository root, preserving paths:
   - `.github/workflows/build-s1010.yml`
   - `s1010/files/etc/uci-defaults/99-tachyon-s1010`
4. Commit both files to branch `s1010`.
5. Open **Actions → Tachyon S1010 firmware → Run workflow**.
6. Send the complete artifact ZIP from the completed run.

Do not upload or flash the image yet. The first run is a build-and-size test.
We must inspect its package resolution, image sizes, included packages and
runtime compatibility before authorizing installation.

## Current limitations deliberately not hidden

- The first candidate retains the stock OpenWrt network configuration and
  standard LuCI pages. It does not yet preconfigure user-specific AWG keys,
  domain lists, or VPN routes; those must be initialized after the image is
  validated and the user imports their own AWG profile.
- The workflow uses the latest official Tachyon Core MIPSEL release but records
  its tag and SHA-256. After the first successful build, pin that release.
- The firmware image-size check is delegated to the official ImageBuilder and
  its device profile. If the Tachyon package exceeds the S1010 partition
  limit, the build must fail; do not strip required system services to force it.
- OpenWrt 25.12 uses APK. The ImageBuilder installs the local Tachyon APK.
- This is a candidate build, not a flash instruction. The original Padavan
  image and recovery path must be preserved.

## Required validation after build

Before any flash decision:
- verify image format and exact output filenames;
- verify ImageBuilder did not remove stock WAN/LAN, Wi-Fi, DHCP, dnsmasq,
  firewall4, dropbear/SSH, LuCI, or the MT7612EN/MT76x2 driver;
- verify `tachyon` and `tachyon-core` are in the final rootfs;
- verify TUN and nftables TProxy modules exist for the exact kernel ABI;
- measure compressed rootfs and free overlay;
- boot using a safe recovery path and test WAN, LAN, both Wi-Fi radios,
  DHCP, DNS, LuCI and SSH before enabling routing;
- only then test AWG, DNS detours, lists, routing sections and Desync.

The Light edition preserves Tachyon's routing sections, conditions, `.trs`
rule sets, outbound clients, Smart DNS/FakeIP and Outbound Desync. It excludes
only the edition's documented Full-only services and views.
