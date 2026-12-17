{
  pkgs,
}:
let
  antigravityVersion = "2.41.1";
  antigravityBuildId = "6030960702128128";
  antigravityReleaseAssets = {
    x86_64-linux = {
      url = "https://storage.googleapis.com/antigravity-public/antigravity-hub/${antigravityVersion}-${antigravityBuildId}/linux-x64/Antigravity.tar.gz";
      hash = "sha256-2bpA/8ZzPGzhnOUuPcuSw1RQWowg8dp1OLENZZHKKDk=";
    };
    aarch64-darwin = {
      url = "https://storage.googleapis.com/antigravity-public/antigravity-hub/${antigravityVersion}-${antigravityBuildId}/darwin-arm/Antigravity.zip";
      hash = "sha256-Xa1v/7bc5A9Iya4pjlZbl35bjGAa+cvr8fZpnusVIgU=";
    };
  };
  antigravityAsset =
    antigravityReleaseAssets.${pkgs.stdenv.hostPlatform.system}
      or (throw "Unsupported Antigravity desktop system: ${pkgs.stdenv.hostPlatform.system}");
in
pkgs.antigravity-hub.overrideAttrs (oldAttrs: {
  version = antigravityVersion;
  src = pkgs.fetchurl {
    inherit (antigravityAsset) url hash;
  };
  # Avoid stripping bundled Linux Electron/Go language_server binaries; upstream
  # pkgs.antigravity-hub already sets dontFixup = true on Darwin for code signing.
  dontStrip = true;
  passthru = (oldAttrs.passthru or { }) // {
    buildId = antigravityBuildId;
  };
  doInstallCheck = true;
  installCheckPhase =
    if pkgs.stdenv.hostPlatform.isDarwin then
      ''
        runHook preInstallCheck
        test -x "$out/bin/antigravity"
        test -x "$out/Applications/Antigravity.app/Contents/MacOS/Antigravity"
        test -f "$out/Applications/Antigravity.app/Contents/Info.plist"
        runHook postInstallCheck
      ''
    else
      ''
        runHook preInstallCheck
        test -x "$out/bin/antigravity"
        test -x "$out/share/antigravity/antigravity"
        test -x "$out/share/antigravity/resources/bin/language_server"
        test -f "$out/share/applications/antigravity-hub.desktop"
        test -f "$out/share/icons/hicolor/512x512/apps/antigravity.png"
        runHook postInstallCheck
      '';
  meta = (oldAttrs.meta or { }) // {
    platforms = builtins.attrNames antigravityReleaseAssets;
  };
})
