{
  description = "llamactl — manage local GGUF models, llama-server profiles and the server";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-parts.url = "github:hercules-ci/flake-parts";
  };

  outputs = inputs@{ flake-parts, ... }:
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
        # Built with the host's pkgs, so the host decides the llama.cpp version.
        llamactl = pkgs.callPackage ./nix/package.nix { };
      in {
        environment.systemPackages = [ llamactl pkgs.llama-cpp ];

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
