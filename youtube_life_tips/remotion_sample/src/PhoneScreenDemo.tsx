import { useCurrentFrame, useVideoConfig } from "remotion";

const rowStyle = { padding: "18px 14px", borderBottom: "1px solid #d3dce3", fontSize: 28 };
const exampleStyle = { padding: "9px 8px", background: "#e8eff5", color: "#506371", textAlign: "center" as const, fontSize: 17 };

const Translation = ({ index, frozen }: { index: number; frozen?: boolean }) => {
  const entries = index === 0 ? ["튀김 정식", "생선회 정식", "생선구이 정식", "우동", "소바"]
    : index === 7 ? ["봉지째 끓는 물에 넣기", "약 5분 데우기", "봉지를 잘라", "그릇에 옮기기"]
    : index === 6 ? ["가라아게 정식", "고등어 된장조림 정식", "생강구이 정식", "함박스테이크 정식"]
    : index === 4 ? ["튀김", "돈가스", "생선구이", "생선조림", "우동"]
    : ["돈가스덮밥", "소고기덮밥", "튀김덮밥", "카레라이스", "라멘"];
  return <>
    <div style={{ padding: "17px 10px", fontSize: 25, textAlign: "center", fontWeight: 700 }}>일본어 → 한국어</div>
    <div style={exampleStyle}>카메라 번역 · 예시</div>
    <div style={{ padding: "14px 12px", margin: "16px 10px", background: "#f6f0e4", borderRadius: 12 }}>
      {entries.map((entry) => <div key={entry} style={{ padding: "15px 1px", fontSize: entry.length > 13 ? 24 : 29,
        lineHeight: 1.38, borderBottom: "1px solid #d8d0be", fontWeight: 700 }}>{entry}</div>)}
    </div>
    <div style={{ textAlign: "center", color: "#617181", fontSize: 20 }}>{frozen ? "멈춘 화면으로 읽기" : "글자가 선명하게 보이도록"}</div>
    <div style={{ textAlign: "center", marginTop: 20 }}>
      <div style={{ width: 54, height: 54, border: "4px solid #65798c", background: frozen ? "#95bfdf" : "#fff",
        borderRadius: "50%", margin: "0 auto 6px" }} />
      <div style={{ fontSize: 22 }}>{frozen ? "촬영한 화면" : "촬영"}</div>
    </div>
  </>;
};

const Languages = ({ done }: { done: boolean }) => <>
  <div style={{ padding: "24px 16px", fontSize: 30, fontWeight: 700 }}>언어 선택</div>
  <div style={exampleStyle}>메뉴 구성 예시</div>
  <div style={{ padding: "18px 12px", color: "#60717d", fontSize: 21 }}>사용할 언어를 내려받아요</div>
  {["일본어", "한국어"].map((language) => <div key={language} style={rowStyle}>
    <div style={{ fontWeight: 700 }}>{language}</div>
    <div style={{ fontSize: 23, color: done ? "#286f52" : "#296b9d", marginTop: 8 }}>
      {done ? "✓ 다운로드됨" : "↓ 다운로드"}
    </div>
  </div>)}
</>;

export const PhoneScreenDemo = ({ index, box }: { index: number; box: number[] }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const seconds = frame / fps;
  const width = box[2] * 720;
  const height = box[3] * 720;
  const scale = width / 320;
  const settings = index === 5 && seconds < 7;
  const offline = index === 0 || index === 5 || index === 7;
  return <div data-screen-reconstruction style={{ position: "absolute", left: box[0] * 720, top: box[1] * 720,
    width, height, overflow: "hidden", background: "#fff", borderRadius: 6, color: "#172631" }}>
    <div style={{ width: 320, minHeight: height / scale, scale, transformOrigin: "0 0", background: "#fff" }}>
      <div style={{ height: 30, display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 10px", fontSize: 16,
        background: offline ? "#e1ecf4" : "#f3f5f7" }}><span>9:41</span><span>{offline ? "비행기 모드 · Wi-Fi 꺼짐" : "Wi-Fi"}</span></div>
      <div style={{ padding: "12px 10px", background: "#183b52", color: "#fff", fontSize: 20, fontWeight: 700 }}>화면 재구성 · 동작 예시</div>
      {index === 1 ? <>
        <div style={{ fontSize: 32, padding: "28px 14px", fontWeight: 700 }}>Google 번역</div>
        <div style={{ textAlign: "center", fontSize: 25, padding: "22px 8px" }}>일본어 → 한국어</div>
        <div style={{ margin: "10px 14px", background: "#edf2f6", borderRadius: 14, padding: "24px 16px", fontSize: 28, color: "#657482", height: 130 }}>텍스트 입력</div>
        <div style={{ margin: "28px 28px", border: "3px solid #3b799f", borderRadius: 24, padding: "22px", textAlign: "center", fontSize: 31, background: "#e2eff7", fontWeight: 700 }}>카메라</div>
      </> : index === 2 ? <Languages done={seconds >= 5} />
        : settings ? <>
          <div style={{ fontSize: 30, padding: "24px 14px", fontWeight: 700 }}>연결 설정</div>
          <div style={exampleStyle}>오프라인 확인 전 설정 예시</div>
          <div style={rowStyle}><div>비행기 모드</div><div style={{ color: "#206a98", marginTop: 10, fontWeight: 700 }}>켜짐</div></div>
          <div style={rowStyle}><div>Wi-Fi</div><div style={{ color: "#63717b", marginTop: 10, fontWeight: 700 }}>꺼짐</div></div>
          <div style={{ padding: "30px 14px", fontSize: 25, lineHeight: 1.6 }}>이 상태로 돌아가서<br />카메라 번역을 확인해요</div>
        </> : index === 6 && seconds < 6 ? <>
          <Languages done />
          <div style={{ margin: "22px 12px", padding: 14, fontSize: 24, lineHeight: 1.5, background: "#fff1d8", borderRadius: 12 }}>다운로드 표시가 없는<br />언어는 내려받을 수 없어요</div>
        </> : <Translation index={index} frozen={index === 4} />}
    </div>
  </div>;
};
