skillsTarget:
{ lib, ... }:
let
  skillsDir = ./skills;
  entries = if builtins.pathExists skillsDir then builtins.readDir skillsDir else { };
in
{
  home.file = lib.concatMapAttrs (
    name: type:
    let
      source = skillsDir + "/${name}";
      isSkill = type == "directory" && ((builtins.readDir source)."SKILL.md" or null) == "regular";
    in
    lib.optionalAttrs isSkill {
      "${skillsTarget}/${name}".source = source;
    }
  ) entries;
}
