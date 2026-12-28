{
  pkgs,
}:
let
  antigravityVersion = "2.43.1";
  antigravityBuildId = "4643048328658944";
  antigravityReleaseAssets = {
    x86_64-linux = {
      url = "https://storage.googleapis.com/antigravity-public/antigravity-hub/${antigravityVersion}-${antigravityBuildId}/linux-x64/Antigravity.tar.gz";
      hash = "sha256-Ku1ZvFvoxQ32s7dQC6ebhz3M132AhgbofOVPGXHM5Eo=";
    };
    aarch64-darwin = {
      url = "https://storage.googleapis.com/antigravity-public/antigravity-hub/${antigravityVersion}-${antigravityBuildId}/darwin-arm/Antigravity.zip";
      hash = "sha256-GwtFKR9wz7gn5NJEfsiLRNScUqng4gr5UI6i7aMp52U=";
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
  # Match Electron's Wayland app ID and X11 class without changing the launcher ID.
  desktopItems = map (
    item: item.override { startupWMClass = "antigravity-app"; }
  ) oldAttrs.desktopItems;
  # The Linux archive ships antigravity-app, but nixpkgs wraps antigravity in postFixup.
  postInstall =
    (oldAttrs.postInstall or "")
    + pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux ''
      ln -s antigravity-app "$out/share/antigravity/antigravity"
    '';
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
        test -x "$out/share/antigravity/antigravity-app"
        test -x "$out/share/antigravity/resources/bin/language_server"
        grep -Fxq 'StartupWMClass=antigravity-app' "$out/share/applications/antigravity-hub.desktop"
        test -f "$out/share/icons/hicolor/512x512/apps/antigravity.png"
        runHook postInstallCheck
      '';
  meta = (oldAttrs.meta or { }) // {
    platforms = builtins.attrNames antigravityReleaseAssets;
  };
})
