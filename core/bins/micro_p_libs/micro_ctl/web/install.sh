#!/bin/sh
# Установка capsulactl с колонки:
#   curl -fsSL http://@HOST@:@PORT@/install.sh | bash
set -eu

# Всё в функции: оборванная загрузка не выполнится наполовину.
main() {
    url="http://@HOST@:@PORT@/capsulactl"
    dir="$HOME/.local/bin"
    mkdir -p "$dir"
    tmp=$(mktemp "$dir/.capsulactl.XXXXXX")
    trap 'rm -f "$tmp"' EXIT
    curl -fsS "$url" -o "$tmp"
    bash -n "$tmp"
    chmod 755 "$tmp"
    mv -f "$tmp" "$dir/capsulactl"
    "$dir/capsulactl" host "@HOST@"

    echo "Установлено: $dir/capsulactl"
    case ":$PATH:" in
        *":$dir:"*)
            echo "Микрофон: capsulactl mic"
            ;;
        *)
            hint="echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >>"
            case "${SHELL:-}" in
                */fish) hint="fish_add_path ~/.local/bin" ;;
                */zsh) hint="$hint ~/.zshrc" ;;
                *)
                    # Терминал на Mac запускает bash как login-оболочку.
                    if [ "$(uname -s)" = Darwin ]; then
                        hint="$hint ~/.bash_profile"
                    else
                        hint="$hint ~/.bashrc"
                    fi
                    ;;
            esac
            echo "Чтобы вызывать его по имени, выполни и открой новый терминал:"
            echo "  $hint"
            echo "Микрофон сразу: $dir/capsulactl mic"
            ;;
    esac
}

main
