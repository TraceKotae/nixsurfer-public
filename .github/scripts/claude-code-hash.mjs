// Rewrite configuration.nix's CLAUDE_CODE_SHA256 marker for the version Renovate has just written
// into the CLAUDE_CODE_VERSION marker beside it (renovate.json's custom manager does that half; npm
// knows the version and nothing about the binary's digest, so this closes the pair in the same
// commit). Runs as a Renovate post-upgrade task — INSIDE Renovate's own container, where there is no
// nix — so the digest is computed the long way: fetch the binary, sha256 it, spell it SRI (base64),
// which is the form `fetchurl { hash = ...; }` takes.
//
// Refuses to write anything it cannot prove: the argument must be a version, the file's VERSION
// marker must already say that same version, and the release must actually have a linux-x64 build.
// On any of those it exits non-zero and leaves the file alone — the version bump then reaches CI
// with a stale hash, and checks.claude-code (flake.nix) fails the PR gate instead of the device.
//
// Local use is the same call: `node .github/scripts/claude-code-hash.mjs <version>` after editing
// the VERSION marker by hand.

import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

const FILE = "configuration.nix";
const version = process.argv[2];

if (!/^\d+\.\d+\.\d+$/.test(version ?? "")) {
  console.error(`usage: claude-code-hash.mjs <version>   (got: ${version ?? "no argument"})`);
  process.exit(1);
}

const before = readFileSync(FILE, "utf8");

const versionMarker = new RegExp(`version = "${version.replace(/\./g, "\\.")}"; # CLAUDE_CODE_VERSION`);
if (!versionMarker.test(before)) {
  console.error(`${FILE}: CLAUDE_CODE_VERSION marker does not say ${version} — refusing to hash a version the pin does not claim`);
  process.exit(1);
}

const hashMarker = /hash = "sha256-[^"]*"; # CLAUDE_CODE_SHA256/;
if (!hashMarker.test(before)) {
  console.error(`${FILE}: no CLAUDE_CODE_SHA256 marker line`);
  process.exit(1);
}

const url = `https://downloads.claude.ai/claude-code-releases/${version}/linux-x64/claude`;
const response = await fetch(url);
if (!response.ok) {
  console.error(`${url} -> HTTP ${response.status} (no linux-x64 build for ${version} yet?)`);
  process.exit(1);
}

const sri = `sha256-${createHash("sha256").update(Buffer.from(await response.arrayBuffer())).digest("base64")}`;
const after = before.replace(hashMarker, `hash = "${sri}"; # CLAUDE_CODE_SHA256`);
writeFileSync(FILE, after);

console.log(`claude-code ${version} -> ${sri}${after === before ? " (already current)" : ""}`);
