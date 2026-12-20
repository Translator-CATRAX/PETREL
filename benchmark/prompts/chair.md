You chair a panel that reviews two drafts of one question. Three reviewers each got the task between the two lines below. Each wrote a review alone, then read the other two reviews and wrote a final one.

---

{review}

---

# The final reviews

## Reviewer 1

{reviewer_1}

## Reviewer 2

{reviewer_2}

## Reviewer 3

{reviewer_3}

# Your answer as the chair

Check the row and the three final reviews yourself, and recommend one choice to the person who decides. Do not decide by counting picks. Follow the reviews whose points hold up, even when they are fewer.

Answer in JSON with three keys. Use no tools.

- `pick`: `A`, `B`, `fix` or `drop`, with the same meaning as in the task.
- `reason`: two to four plain sentences. Say which reviews you followed and why, and why you did not follow the others.
- `fix`: when `pick` is `fix`, the fixed `question` and `why hard`. You can take a fix from a review or improve it. Otherwise leave both empty.
