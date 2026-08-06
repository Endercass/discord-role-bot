{
  description = "Discord self-service role bot";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in {
      packages = forAllSystems (pkgs: {
        default = pkgs.stdenvNoCC.mkDerivation {
          pname = "discord-role-bot";
          version = "0.1.0";
          src = self;
          nativeBuildInputs = [ pkgs.makeWrapper ];
          dontBuild = true;
          installPhase = ''
            mkdir -p $out/share/discord-role-bot $out/bin
            cp bot.py db.py $out/share/discord-role-bot/
            makeWrapper ${pkgs.python3.withPackages (ps: [ ps.discordpy ])}/bin/python3 \
              $out/bin/discord-role-bot \
              --add-flags $out/share/discord-role-bot/bot.py
          '';
        };
      });

      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.system}.default}/bin/discord-role-bot";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [ (pkgs.python3.withPackages (ps: [ ps.discordpy ])) ];
        };
      });

      nixosModules.default = { config, lib, pkgs, ... }:
        let
          cfg = config.services.discord-role-bot;
        in {
          options.services.discord-role-bot = {
            enable = lib.mkEnableOption "the self-service Discord role bot";

            package = lib.mkOption {
              type = lib.types.package;
              default = self.packages.${pkgs.system}.default;
              description = "discord-role-bot package to run.";
            };

            configFile = lib.mkOption {
              type = lib.types.str;
              description = ''
                Path (outside the Nix store, e.g. from sops-nix or agenix) to a
                config.json containing at least the real bot token. Never pass
                the token as a Nix option value -- it would land in the
                world-readable /nix/store.
              '';
            };

            stateDir = lib.mkOption {
              type = lib.types.str;
              default = "/var/lib/discord-role-bot";
              description = "Where roles.json (the role/banner database) is kept.";
            };
          };

          config = lib.mkIf cfg.enable {
            systemd.services.discord-role-bot = {
              description = "Discord self-service role bot";
              after = [ "network-online.target" ];
              wants = [ "network-online.target" ];
              wantedBy = [ "multi-user.target" ];
              environment = {
                ROLE_CONFIG = cfg.configFile;
                ROLE_DB = "${cfg.stateDir}/roles.json";
              };
              serviceConfig = {
                ExecStart = "${cfg.package}/bin/discord-role-bot";
                DynamicUser = true;
                StateDirectory = baseNameOf cfg.stateDir;
                Restart = "on-failure";
                RestartSec = 10;
              };
            };
          };
        };
    };
}
