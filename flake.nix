{
  description = "phone-tools: stdlib-only adb helpers for an Android phone's screen, keyguard and boot state";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      lib = nixpkgs.lib;
      # Pure Python and stdlib only, so both Linux systems are first class.
      # A builder for the other architecture still needs a remote builder or
      # emulation, but evaluation does not.
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));
    in
    {
      packages = forAllSystems (
        pkgs:
        let
          # One version source for the package, the wheel and the flake.
          version = lib.strings.trim (builtins.readFile ./phone_tools/VERSION);
          phone-tools = pkgs.python3Packages.buildPythonApplication {
            pname = "phone-tools";
            inherit version;
            pyproject = true;
            src = lib.cleanSource ./.;
            build-system = [ pkgs.python3Packages.setuptools ];
            # The fake-adb suite runs in CI, not in the Nix sandbox; keeping the
            # build to the wheel makes the package a plain pure-Python build.
            doCheck = false;
            meta = {
              description = "Device-state helpers for an adb-attached Android phone";
              homepage = "https://github.com/MBanucu/phone-tools";
              license = lib.licenses.gpl3Plus;
              mainProgram = "phone-state";
            };
          };
        in
        {
          inherit phone-tools;
          default = phone-tools;
        }
      );

      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.phone-tools}/bin/phone-state";
          meta.description = "Print one JSON object describing the attached phone";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [
            self.packages.${pkgs.stdenv.hostPlatform.system}.phone-tools
            pkgs.python3
            pkgs.android-tools
          ];
        };
      });

      formatter = forAllSystems (pkgs: pkgs.nixfmt);
    };
}
