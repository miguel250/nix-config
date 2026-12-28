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
  skillsTarget = ".gemini/config/skills";

  writableRoots = [
    "${homeDir}/${skillsTarget}"
  ]
  ++ sharedWritableRoots;

  antigravityConfigAttrs = {
    plugins = {
      swarm = {
        enabled = true;
      };
    };

    userSettings = {
      permissionPreset = "AGENT_PERMISSION_PRESET_AUTO";
      autoExecutionPolicy = "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO";
      enableTerminalSandbox = true;
      sandboxAllowNetwork = true;
      nonWorkspaceFileAccessPolicy = "AGENT_SETTING_POLICY_ASK";
      internetAccessPolicy = "AGENT_SETTING_POLICY_ALLOW";
      verboseConversationSteps = true;
      contextUsageIndicatorEnabled = true;

      customThemeSeedsDark = {
        background = "#141617";
        codeForegroundOverride = "#a9b665";
        foregroundOverride = "#d4be98";
        preset = "Gruvbox Material";
        primary = "#e78a4e";
        primaryForegroundOverride = "#141617";
      };

      orchestratorModel = "MODEL_PLACEHOLDER_M535";
      orchestratorExecutorModel = "MODEL_PLACEHOLDER_M559";

      # Each host keeps its own Remote Control device name.
      remoteControlEnabled = true;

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
  imports = [ (import ../agents/skills.nix skillsTarget) ];

  home.packages = lib.mkAfter [ antigravityDesktop ];
  home.file.".gemini/config/AGENTS.md".source = ../agents/AGENTS.md;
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
