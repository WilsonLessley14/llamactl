{
  description = "llamactl — manage local GGUF models, llama-server profiles and the server";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-parts.url = "github:hercules-ci/flake-parts";
  };

  outputs = inputs@{ self, flake-parts, ... }:
    flake-parts.lib.mkFlake { inherit inputs; } {
      imports = [ flake-parts.flakeModules.modules ];
      systems = [ "aarch64-darwin" ];

      perSystem = { pkgs, ... }: {
        packages.default = pkgs.callPackage ./nix/package.nix { };
        devShells.default = pkgs.mkShell {
          packages = [ (pkgs.python3.withPackages (ps: [ ps.pytest ])) pkgs.ruff pkgs.curl ];
        };
      };

      flake.modules.darwin.llamactl = { pkgs, lib, ... }: let
        # From this flake's nixpkgs, not the host's, so llama.cpp can be updated
        # without touching the rest of the system.
        llamactl = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      in {
        environment.systemPackages = [ llamactl llamactl.llama-cpp ];

        # A fixed entry point: model and flags come from the active profile, so
        # changing them needs `llamactl restart`, not a rebuild.
        launchd.user.agents.llama-server.serviceConfig = {
          Label = "local.llama-server";
          ProgramArguments = [ (lib.getExe llamactl) "serve" ];
          RunAtLoad = false;
          KeepAlive = false;
        };
      };
    };
}
