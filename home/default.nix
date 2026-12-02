{
  config,
  ...
}:
let
  shellAliases = import ./shell.nix;
in
{
  manual.manpages.enable = false;

  imports = [
    ./programs/ghostty.nix
    ./programs/antigravity
    ./programs/codex
    ./programs/git.nix
    ./programs/nvm
  ];

  programs = {
    home-manager.enable = true;
    direnv = {
      enable = true;
      nix-direnv.enable = true;
    };
    starship.enable = true;
    zsh = {
      enable = true;
      enableCompletion = true;
      dotDir = config.home.homeDirectory;
      zplug = {
        enable = true;
      };
      inherit shellAliases;
    };
  };
}
