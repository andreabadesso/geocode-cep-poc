{
  description = "geocode-ceps: CNEFE 2022 → SQLite local com lat/lon de todos os CEPs brasileiros";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };

        python = pkgs.python312.withPackages (ps: with ps; [
          polars
          pyarrow
          requests
        ]);
      in
      {
        devShells.default = pkgs.mkShell {
          packages = [
            python
            pkgs.sqlite
            pkgs.curl
            pkgs.jq
          ];

          shellHook = ''
            echo ""
            echo "geocode-ceps dev shell"
            echo "  python : $(python3 --version 2>&1)"
            echo "  sqlite : $(sqlite3 --version | cut -d' ' -f1)"
            echo "  polars : $(python3 -c 'import polars; print(polars.__version__)' 2>&1)"
            echo ""
            echo "build SQLite from parquets:"
            echo "    python3 build_sqlite.py"
            echo ""
            echo "query SQLite:"
            echo "    sqlite3 ceps.db \"SELECT lat, lon FROM cep WHERE cep = '08090-100';\""
            echo ""
          '';
        };
      });
}
