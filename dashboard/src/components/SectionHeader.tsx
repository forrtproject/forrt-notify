import { Verdict, type Answer } from "./Tone";

export function SectionHeader({ id, question, answer }: { id: string; question: string; answer?: Answer | null }) {
  return (
    <header className="section-header" id={id}>
      <h2>{question}</h2>
      <p className="answer">
        {answer ? (
          <>
            <Verdict tone={answer.tone}>{answer.verdict}</Verdict>
            <span>{answer.text}</span>
          </>
        ) : (
          <span className="skeleton answer-skeleton" aria-hidden="true" />
        )}
      </p>
    </header>
  );
}
