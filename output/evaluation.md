# Bonus A: LLM labels vs. labelled_sample.csv

Sample size: 20 comments.

| Field | Agreement |
|---|---|
| topic | 16/20 (80%) |
| sentiment | 19/20 (95%) |
| side_effect_flag | 19/20 (95%) |
| all three fields | 15/20 (75%) |

**Missed side effects (team said true, we said false): 0**

## Disagreements

| Comment | Text | Field | Team | Pipeline | Pipeline reason |
|---|---|---|---|---|---|
| CM001577 | Hmm wer hat die Werbung gemacht? Musik ist super | topic | other | usage_question | Asks about the advertisement and music, no side effects mentioned. |
| CM001868 | Hmm dermolyx hat an meinen Ellbogen nichts verändert! | topic | effect | side_effect | The cream did not improve the writer's eczema on their elbows. |
| CM001868 | Hmm dermolyx hat an meinen Ellbogen nichts verändert! | side_effect_flag | false | true | The cream did not improve the writer's eczema on their elbows. |
| CM001039 | Hmm nice video 😄 👍 | topic | other | effect | The comment is positive about the video. |
| CM002653 | Also wer hat die Werbung gemacht? Musik ist super | topic | other | usage_question | Asks about the advertisement and music, no side effects mentioned. |
| CM001828 | Krass. Darf man Gastrelle in der Schwangerschaft nehmen? 🙏 | sentiment | neutral | negative | Asks about the safety of using Gastrelle during pregnancy. |
