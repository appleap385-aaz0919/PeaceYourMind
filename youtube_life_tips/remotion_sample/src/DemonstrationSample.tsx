import { Audio } from "@remotion/media";
import { loadFont } from "@remotion/fonts";
import { PhoneScreenDemo } from "./PhoneScreenDemo";
import {
  AbsoluteFill,
  CanvasImage,
  Composition,
  Sequence,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

await Promise.all([
  loadFont({ family: "DemoKorean", url: staticFile("generated/Malgun.ttf"), weight: "400" }),
  loadFont({ family: "DemoKorean", url: staticFile("generated/Malgun-Bold.ttf"), weight: "700" }),
]);

type Caption = {
  text: string;
  startMs: number;
  endMs: number;
  timestampMs: number | null;
  confidence: number | null;
};
type Scene = {
  heading: string;
  narration: string;
  image: string;
  audio: string;
  start: number;
  frames: number;
  captions: Caption[];
  screenBox?: number[];
  screenDemo?: number;
};
export type DemonstrationProps = { frames: number; scenes: Scene[]; topic?: string };

const TimedCaption = ({ captions }: { captions: Caption[] }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const ms = (frame / fps) * 1000;
  const caption = captions.find((item) => item.startMs <= ms && ms < item.endMs);
  return (
    <div style={{ position: "absolute", left: 48, right: 48, top: 1045, height: 132,
      display: "flex", alignItems: "center", justifyContent: "center", textAlign: "center",
      fontSize: 39, fontWeight: 700, lineHeight: 1.43, wordBreak: "keep-all", color: "#fffdf4" }}>
      {caption?.text ?? ""}
    </div>
  );
};

const DemonstrationScene = ({ scene, index, count, topic }: { scene: Scene; index: number; count: number; topic?: string }) => {
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: 42, top: 52, color: "#a7d3ed", fontSize: 22,
        letterSpacing: 2, fontWeight: 700 }}>하루 생활꿀팁</div>
      <div style={{ position: "absolute", right: 42, top: 54, color: "#c4ccd1", fontSize: 21 }}>{scene.screenBox ? "AI 재현 · 화면 재구성" : "AI 재현"}</div>
      <div style={{ position: "absolute", top: 108, left: 42, right: 36, fontSize: 51, lineHeight: 1.25,
        letterSpacing: -1.7, fontWeight: 700, whiteSpace: "pre-line" }}>{scene.heading}</div>

      <div data-main-photo style={{ position: "absolute", top: 260, left: 0, width: 720, height: 720,
        background: "#17232a", overflow: "hidden" }}>
        <CanvasImage src={staticFile(scene.image)} style={{ width: "100%", height: "100%", objectFit: "contain" }} />
        {scene.screenBox && <PhoneScreenDemo index={scene.screenDemo ?? index} box={scene.screenBox} />}
      </div>
      <TimedCaption captions={scene.captions} />
      <Audio src={staticFile(scene.audio)} />
      <div style={{ position: "absolute", left: 42, right: 42, top: 1205, display: "flex", justifyContent: "space-between",
        color: "#a2b1b8", fontSize: 19 }}>
        <span>{index === 0 ? "완성 모습" : `${index} / ${count - 1} 단계`}</span>
        <span>{topic}</span>
      </div>
    </AbsoluteFill>
  );
};

const Progress = ({ frames }: { frames: number }) => {
  const frame = useCurrentFrame();
  return <div style={{ position: "absolute", top: 1242, left: 42, right: 42, height: 4, background: "#283c48" }}>
    <div style={{ height: "100%", width: `${100 * frame / Math.max(1, frames - 1)}%`, background: "#a7d3ed" }} />
  </div>;
};

export const DemonstrationSample = ({ scenes, frames, topic }: DemonstrationProps) => (
  <AbsoluteFill style={{ background: "#0c171f", color: "#fffdf4", fontFamily: "DemoKorean", overflow: "hidden" }}>
    {scenes.map((scene, index) => (
      <Sequence key={scene.image} name={scene.heading.replaceAll("\n", " ")} from={scene.start} durationInFrames={scene.frames}>
        <DemonstrationScene scene={scene} index={index} count={scenes.length} topic={topic} />
      </Sequence>
    ))}
    <Progress frames={frames} />
  </AbsoluteFill>
);

export const DemonstrationComposition = () => (
  <Composition id="PhotoDemonstration" component={DemonstrationSample} width={720} height={1280} fps={15}
    durationInFrames={1} defaultProps={{ frames: 1, scenes: [] }}
    calculateMetadata={({ props }) => ({ durationInFrames: props.frames })} />
);
