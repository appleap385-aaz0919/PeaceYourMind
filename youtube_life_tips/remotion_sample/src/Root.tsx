import { MyComposition } from "./Composition";
import { TshirtComposition } from "./TshirtSample";
import { DemonstrationComposition } from "./DemonstrationSample";

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <MyComposition />
      <TshirtComposition />
      <DemonstrationComposition />
    </>
  );
};
