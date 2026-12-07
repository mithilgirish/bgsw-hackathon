import type { Metadata } from "next";
import "../_control-tower/control-tower.css";
import "./_report/evaluation.css";
import { Report } from "./_report/Report";

export const metadata: Metadata = {
  title: "LogPulse · Evaluation",
  description: "How well LogPulse warns about failures in Hadoop cluster logs",
};

export default function EvaluationPage() {
  return <Report />;
}
