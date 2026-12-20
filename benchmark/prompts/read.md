Read one question that a person typed, and say what it asks.

A knowledge graph should answer it. The graph holds general facts that link one thing to another, such as "this drug treats this disease". It can answer these types of question, one alone or two in a row, where the answers of the first are the known things of the second:

{types}

The question: {question}

- `thing`: the one disease, symptom, drug, chemical or gene that the question is about, by its usual medical name. Give only the name.
- `types`: the name of the type it asks, or the two names in order when the question goes through a step in between.
- `refuse`: true when the graph cannot answer the question with these types. Then leave `thing` and `types` empty.

Answer what the question says, not what would be easier to answer. Use no tools.
