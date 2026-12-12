import crypto from "crypto";
import * as cheerio from "cheerio";
import path from "path";
import fs from "fs";

const extRegex = /\.(png|jpg|jpeg|svg|webp|gif)$/;
const remoteRegex = /^https?:/;
const isImageFile = (file) => extRegex.test(file);
const isRelative = (url) => !remoteRegex.test(url);
const isProduction = process.env.ELEVENTY_RUN_MODE === "build";

export async function transformParser(content) {
  const outputPath = this.page.outputPath;
  const inputPath = this.page.inputPath;

  if (!outputPath || !outputPath.endsWith(".html")) return content;
  if (!inputPath.endsWith(".md")) return content;
  if (!content.includes("<img") && !content.includes("<a")) return content;

  const templateDir = path.dirname(path.resolve(inputPath));
  const outputDir = path.dirname(path.resolve(outputPath));

  const $ = cheerio.load(content);
  const elements = $("img[src], a[href]")
    .toArray()
    .filter((img) => {
      const src = img.attribs[img.name === "a" ? "href" : "src"];
      return src && !/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(src) && isRelative(src) && isImageFile(src);
    });

  if (!elements.length) return content;

  const copied = new Map();
  await Promise.all(
    elements.map(async (img) => {
      const attribute = img.name === "a" ? "href" : "src";
      const src = img.attribs[attribute];
      const sourcePath = path.join(templateDir, src);

      if (!fs.existsSync(sourcePath)) {
        console.warn(
          `[assets] Missing image "${src}" referenced from "${inputPath}".`
        );
        return;
      }

      if (!copied.has(src)) {
        copied.set(src, (async () => {
          const paths = await buildPaths(templateDir, outputDir, src);
          fs.mkdirSync(paths.destDir, { recursive: true });
          await fs.promises.copyFile(paths.sourcePath, paths.destPath);
          return paths;
        })());
      }
      const paths = await copied.get(src);
      $(img).attr(attribute, paths.newSrc);
    })
  );

  return $.html();
}

async function buildPaths(templateDir, outputDir, src) {
  const assetPath = path.join(templateDir, src);
  const assetDir = path.dirname(assetPath);
  const assetSubdir = path.relative(templateDir, assetDir);
  const assetBasename = path.basename(assetPath);
  const ext = path.extname(assetBasename);

  let destDir = path.join(outputDir, assetSubdir);
  let destPath = path.join(destDir, assetBasename);
  let relativeDestPath = path.join("./", assetSubdir, assetBasename);

  if (isProduction) {
    const hash = await hashFile(assetPath);
    destDir = outputDir;
    destPath = path.join(destDir, hash + ext);
    relativeDestPath = `./${hash + ext}`;
  }

  return {
    newSrc: relativeDestPath,
    sourceDir: assetDir,
    sourcePath: assetPath,
    destDir: destDir,
    destPath,
  };
}

function hashFile(filename) {
  return new Promise((resolve, reject) => {
    let shasum = crypto.createHash("sha1");
    try {
      let s = fs.ReadStream(filename);
      s.on("data", function (data) {
        shasum.update(data);
      });
      s.on("end", function () {
        const hash = shasum.digest("hex");
        return resolve(hash);
      });
    } catch (error) {
      return reject(error);
    }
  });
}
