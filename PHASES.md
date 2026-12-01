# StudyPilot implementation map

| Area | Status in this package |
|---|---|
| Phase 1: topic-first discovery, subject navigation, course catalogue, curriculum preference | Implemented in frontend |
| Phase 2: adaptive tutor, AI learning path, starter diagnostic, prerequisite maps, Learning DNA signals | Implemented in MVP form |
| Phase 3: interactive learning | Starter simulations and visualisers implemented; expand subject coverage next |
| Phase 4: exam and revision | Existing quiz/exam prep retained; timed quiz mode and spaced repetition added; full past-paper marking pipeline remains future work |
| Phase 5: community, teacher and parent tools | Product UI previews only; secure multi-user features not activated |
| Phase 6: commercial platform | Commercial plan preview and requirements documented; authentication, payments and billing are not implemented |
| Knowledge Graph | Starter prerequisite maps implemented for selected disciplines |
| Learn Anything | Existing topic-first AI lesson route retained and integrated with course discovery |
| Proof of Mastery Passport | Progress-backed learning record and PDF export implemented; not accredited or externally verified |
| Performance and loading experience | Reduced expensive CSS paint effects and added animated loading/page transitions; API generation itself remains dependent on Groq and research latency |

## Recommended next engineering steps

1. Add authenticated user accounts and migrate student ownership from localStorage IDs to server-verified identities.
2. Add syllabus upload/versioning and curriculum-source verification before claiming alignment.
3. Expand knowledge graphs with curriculum-specific concept IDs and prerequisite confidence.
4. Add true streaming from the model provider and cache repeat research queries to reduce perceived and actual latency.
5. Build moderated group features and teacher/guardian permissions only after the security foundation is complete.
6. Integrate subscription billing and school licensing after server-side entitlement enforcement is ready.
