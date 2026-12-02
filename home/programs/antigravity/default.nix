{
  config,
  pkgs,
  lib,
  ...
}:
let
  jsonFormat = pkgs.formats.json { };
  homeDir = config.home.homeDirectory;

  antigravityDesktop = import ./package.nix { inherit pkgs; };
  sharedWritableRoots = import ../agents/writable-roots.nix homeDir;

  writableRoots = [
    "${homeDir}/.gemini/config/skills"
  ]
  ++ sharedWritableRoots;

  antigravityConfigAttrs = {
    plugins = {
      swarm = {
        enabled = true;
      };
    };

    userSettings = {
      permissionPreset = "AGENT_PERMISSION_PRESET_DEFAULT";
      autoExecutionPolicy = "CASCADE_COMMANDS_AUTO_EXECUTION_PROCEED_IN_SANDBOX";
      enableTerminalSandbox = true;
      sandboxAllowNetwork = true;
      nonWorkspaceFileAccessPolicy = "AGENT_SETTING_POLICY_ASK";
      internetAccessPolicy = "AGENT_SETTING_POLICY_ALLOW";
      verboseConversationSteps = true;
      contextUsageIndicatorEnabled = true;

      globalPermissionGrants = {
        allow = (map (path: "write_file(${path})") writableRoots) ++ [
          "read_url(*)"
        ];
      };
    };
  };

  antigravityConfigFile = jsonFormat.generate "antigravity-config.json" antigravityConfigAttrs;
  antigravityConfigPath = "${homeDir}/.gemini/config/config.json";
in
{
  home.packages = lib.mkAfter [ antigravityDesktop ];
  home.file.".gemini/config/AGENTS.md".source = ../agents/AGENTS.md;
  home.file.".gemini/config/skills/frontend-design".source = ../agents/skills/frontend-design;
  home.file.".gemini/config/skills/notebook".source = ../agents/skills/notebook;
  home.activation.antigravityWritableRoots = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    for writableRoot in ${lib.escapeShellArgs writableRoots}; do
      run ${pkgs.coreutils}/bin/mkdir -p -- "$writableRoot"
    done
  '';
  home.activation.antigravityConfigWritable = lib.hm.dag.entryAfter [ "antigravityWritableRoots" ] ''
    run ${pkgs.python3}/bin/python ${./sync-config.py} \
      ${antigravityConfigFile} \
      ${lib.escapeShellArg antigravityConfigPath}
  '';
}
