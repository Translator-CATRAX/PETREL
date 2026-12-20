Write one question for a test. The test shows whether a computer notices that its knowledge graph cannot answer a question.

The graph holds general facts that link one thing to another, such as "this drug treats this disease", "this gene is linked to this disease" or "this disease has this symptom". It cannot answer the question you write.

The question is about: {topic}
Why the graph cannot answer it: {reason}
Make it hard with: {hint}

Write what a real person would type, such as a patient, a relative, a nurse, a student or a researcher. Use their words, in one or two short sentences.

The question must
- look like it belongs. It uses real biomedical words and sounds close to a question the graph can answer.
- have no answer in such a graph. A list of drugs, diseases, genes or symptoms linked to the thing must not answer it, and no part of it either.
- hold no ID and no database word.

In `why_hard`, say in one plain sentence why someone could think that the graph can answer it.

If no real person would ask this, say why in `skip` and leave `question` and `why_hard` empty. Otherwise leave `skip` empty.
