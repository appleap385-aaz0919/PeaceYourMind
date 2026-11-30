import { bundle } from "@remotion/bundler";
import { renderMedia, renderStill, selectComposition } from "@remotion/renderer";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const out = path.resolve(process.argv[2] ?? "../work/samples/2026-11-30-duvet-roll");
const inputProps = JSON.parse(await readFile(path.join(out, "metadata.json"), "utf8"));
const stem = inputProps.outputStem ?? "life-tip-duvet-roll";
const started = Date.now();
const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts"), outDir: path.join(out, "bundle"), rspack: true });
const composition = await selectComposition({ serveUrl, id: "PhotoDemonstration", inputProps });
if (process.argv.includes("--stills")) {
  for (const index of [0, 2, 5]) {
    const scene = inputProps.scenes[index];
    await renderStill({ serveUrl, composition, inputProps, imageFormat: "png",
      frame: scene.start + Math.floor(scene.frames * 0.7),
      output: path.join(out, `preflight-${index}.png`), overwrite: true });
  }
  console.log("Preflight frames complete.");
  process.exit(0);
}
let last = -1;
await renderMedia({
  serveUrl, composition, inputProps, codec: "h264", crf: 19, x264Preset: "fast", concurrency: 1,
  outputLocation: path.join(out, `${stem}-render.mp4`), overwrite: true,
  ffmpegOverride: ({ args }) => ["-threads", "1", "-filter_threads", "1", ...args.slice(0, -1), "-threads", "1", args.at(-1)],
  onProgress: ({ progress }) => {
    const step = Math.floor(progress * 10);
    if (step !== last) { last = step; console.log(`Render ${step * 10}%`); }
  },
});
await writeFile(path.join(out, "render-receipt.json"), JSON.stringify({
  renderer: "Remotion 4.0.542", composition: composition.id, width: composition.width, height: composition.height,
  fps: composition.fps, frames: composition.durationInFrames, renderSeconds: (Date.now() - started) / 1000,
  uploaded: false, previewServerStarted: false,
}, null, 2) + "\n");
console.log("Sample render complete.");
