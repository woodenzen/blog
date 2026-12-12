import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { load } from "cheerio";

process.env.ELEVENTY_RUN_MODE = "build";
const { transformParser } = await import("../lib/modules/assets/parser.js");
const directory = await mkdtemp(path.join(os.tmpdir(), "wooden-zen-assets-"));
try {
  const source = path.join(directory, "source");
  const output = path.join(directory, "built/n/post");
  await mkdir(path.join(source, "media"), { recursive: true });
  const image = Buffer.from("original image bytes");
  const linkedImage = Buffer.from("linked image original bytes");
  await writeFile(path.join(source, "media/photo.jpg"), image);
  await writeFile(path.join(source, "media/link-only.png"), linkedImage);
  const result = await transformParser.call({ page: { inputPath: path.join(source, "post.md"), outputPath: path.join(output, "index.html") } }, '<p><a href="media/photo.jpg"><img src="media/photo.jpg" alt="Original"></a></p><a href="media/link-only.png">Full image</a><a href="https://example.org/external.jpg">External</a>');
  const $ = load(result);
  const hash = crypto.createHash("sha1").update(image).digest("hex");
  assert.equal($("img").attr("src"), `./${hash}.jpg`);
  assert.equal($("a").first().attr("href"), $("img").attr("src"));
  assert.deepEqual(await readFile(path.join(output, `${hash}.jpg`)), image);
  const linkHash = crypto.createHash("sha1").update(linkedImage).digest("hex");
  assert.equal($("a").eq(1).attr("href"), `./${linkHash}.png`);
  assert.deepEqual(await readFile(path.join(output, `${linkHash}.png`)), linkedImage);
  assert.equal($("a").last().attr("href"), "https://example.org/external.jpg");
  console.log("Production assets passed: displayed and clickable images use the same saved bytes; image-only links work; external links stay intact.");
} finally {
  await rm(directory, { recursive: true, force: true });
}
