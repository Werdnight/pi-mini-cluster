import Console from "../frontend/Console";

export default function Page() {
  return <Console preview={process.env.NODE_ENV !== "production"} />;
}
