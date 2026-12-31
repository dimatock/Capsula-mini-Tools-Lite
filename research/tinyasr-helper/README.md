# Программа `tinyasr` для колонки

Исходник `core/bins/micro_p_libs/micro_asr/bins/tinyasr`: загружает модель
[TinyASR](https://github.com/dkaraush/tinyasr) (Apache-2.0, текст в
`LICENSE`) и разбирает записи, которые кладёт рядом движок
`micro_asr/engines/tinyasr.py`.

Сборка в контейнере с Rust 1.85 или новее:

```sh
cd research/tinyasr-helper
git clone --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr.git tinyasr
git -C tinyasr sparse-checkout set --no-cone /src/ /include/ /Cargo.toml /README.md
git -C tinyasr checkout c2e03f26442ab2e4b9e14c3919a85eede2f86d84
git -C tinyasr apply ../single-pass.patch
rustup target add aarch64-unknown-linux-musl
cargo build --release --target aarch64-unknown-linux-musl
```

`single-pass.patch` отключает определение конца реплики внутри библиотеки:
это до двух лишних проходов по записи, а конец фразы решает агент. На 300
записях разбор стал короче на 10-40 %, верных ответов столько же.

Полный `git clone` скачал бы около 2 ГБ: модели лежат в истории
репозитория. Папки `tinyasr` и `target` не коммитить.
