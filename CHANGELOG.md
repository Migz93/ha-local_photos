# Changelog

## [3.0.1](https://github.com/Migz93/ha-local_photos/compare/v3.0.0...v3.0.1) (2026-12-07)


### Bug Fixes

* **ci:** track toolchain updates in separate batches ([#58](https://github.com/Migz93/ha-local_photos/issues/58)) ([1e53d7b](https://github.com/Migz93/ha-local_photos/commit/1e53d7be573b06ff064f2b13db414d6e43e7a04e))

## [3.0.0](https://github.com/Migz93/ha-local_photos/compare/v2.4.1...v3.0.0) (2026-11-24)


### ⚠ BREAKING CHANGES

* Home Assistant 2026.11.0 or newer is required to install this release.

### Maintenance

* sync updates from integration blueprint template ([#52](https://github.com/Migz93/ha-local_photos/issues/52)) ([70f5cd4](https://github.com/Migz93/ha-local_photos/commit/70f5cd4628c36bbac98b2778d07a68f68852cb41))

## [2.4.1](https://github.com/Migz93/ha-local_photos/compare/v2.4.0...v2.4.1) (2026-10-02)


### Bug Fixes

* **api:** catalog multi-picture JPEG (MPO) photos ([d6ef335](https://github.com/Migz93/ha-local_photos/commit/d6ef3356218e52e2b46467abed5e886b6b8dfd60)), closes [#30](https://github.com/Migz93/ha-local_photos/issues/30)
* **coordinator:** catalog photos in the background after setup ([48f8d43](https://github.com/Migz93/ha-local_photos/commit/48f8d43dba1cb62e693fe541ee4d9758e29763c2)), closes [#30](https://github.com/Migz93/ha-local_photos/issues/30)

## [2.4.0](https://github.com/Migz93/ha-local_photos/compare/v2.3.5...v2.4.0) (2026-09-23)


### Features

* redesign local photo pipeline ([4c24573](https://github.com/Migz93/ha-local_photos/commit/4c24573b348a7840d509558ce9fc9477348786f8))

## [2.3.5](https://github.com/Migz93/ha-local_photos/compare/v2.3.4...v2.3.5) (2026-09-12)


### Bug Fixes

* **coordinator:** prevent combined image request failures ([#31](https://github.com/Migz93/ha-local_photos/issues/31)) ([c23f458](https://github.com/Migz93/ha-local_photos/commit/c23f45881df86b23f9ffd328f727d92219b1dfa2)), closes [#30](https://github.com/Migz93/ha-local_photos/issues/30)

## [2.3.4](https://github.com/Migz93/ha-local_photos/compare/v2.3.3...v2.3.4) (2026-08-22)


### Maintenance

* force release ([e951b71](https://github.com/Migz93/ha-local_photos/commit/e951b71d674f2621d9d51a9fde502d178f9ec7f9))

## [2.3.3](https://github.com/Migz93/ha-local_photos/compare/v2.3.2...v2.3.3) (2026-08-12)


### Bug Fixes

* suppress combine images argument lint ([a1032a7](https://github.com/Migz93/ha-local_photos/commit/a1032a784c1f794f2ddc2b94e3710124ade22319))

## [2.3.2](https://github.com/Migz93/ha-local_photos/compare/v2.3.1...v2.3.2) (2026-06-04)

### Bug Fixes

- multi-album config now creates a single merged camera entity ([add5413](https://github.com/Migz93/ha-local_photos/commit/add54135b7a6ff449d9025b444f4a0dd1c93de91))

## [2.3.1](https://github.com/Migz93/ha-local_photos/compare/v2.3.0...v2.3.1) (2026-06-04)

### Bug Fixes

- allow the same album folder to appear in multiple camera entities ([f08673c](https://github.com/Migz93/ha-local_photos/commit/f08673c0c8beee5d8795c9aead15ca28f0400c2d))

## [2.3.0](https://github.com/Migz93/ha-local_photos/compare/v2.2.0...v2.3.0) (2026-06-04)

### Features

- allow multiple album folders per camera entity ([f6dfd14](https://github.com/Migz93/ha-local_photos/commit/f6dfd1463f644ace41fe21910f64c4e11d418573))

## [2.2.0](https://github.com/Migz93/ha-local_photos/compare/v2.1.0...v2.2.0) (2026-05-26)

### Bug Fixes

- allow duplicate album names across different folders ([18b701b](https://github.com/Migz93/ha-local_photos/commit/18b701b1fc5ba2926984adc874275018a4306564))

### Maintenance

- sync blueprint template updates and dependency tooling

## [2.1.0](https://github.com/Migz93/ha-local_photos/compare/v2.0.4...v2.1.0) (2026-04-26)

### Features

- rebuild local photos integration for v2.1.0 ([d5ced48](https://github.com/Migz93/ha-local_photos/commit/d5ced4811e11715ad8a874058fa89122252741c5))
