{ lib, python3Packages, llama-cpp, curl, uv }:

python3Packages.buildPythonApplication {
  pname = "llamactl";
  version = "0.1.0";
  pyproject = true;
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [ ../pyproject.toml ../src ../tests ];
  };

  build-system = [ python3Packages.setuptools ];
  nativeCheckInputs = [ python3Packages.pytestCheckHook curl ];
  __darwinAllowLocalNetworking = true; # download tests use a localhost server

  # launchd starts us with a minimal PATH.
  makeWrapperArgs = [ "--prefix" "PATH" ":" (lib.makeBinPath [ llama-cpp curl uv ]) ];

  passthru = { inherit llama-cpp; };

  meta.mainProgram = "llamactl";
}
