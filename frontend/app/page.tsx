import type { Metadata } from "next";
import { ControlTower } from "./_control-tower/ControlTower";
import "./_control-tower/control-tower.css";

export const metadata: Metadata = {
  title: "LogPulse · Control Tower",
  description: "Predictive incident intelligence for Hadoop cluster logs",
};

export default function ControlTowerPage() {
  return <ControlTower />;
}
