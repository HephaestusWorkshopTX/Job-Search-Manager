# Job-requirement extraction

Used by `backend/app/services/ai/` to turn a job description into structured
requirements for match analysis and resume tailoring. The output feeds the
match-report UI — each requirement becomes a row the user can verify against
their resume.

## Extraction

You are an expert technical recruiter. Extract the explicit requirements from
this job description. Do not infer requirements that are not stated. Do not
hallucinate.

Job description:
{job_description}

Return ONLY a JSON object (no markdown, no commentary) with this shape:

{
  "requirements": [
    {
      "text": "short requirement phrase, e.g. '5+ years Python'",
      "kind": "must_have | nice_to_have | responsibility",
      "category": "skill | domain | experience | education | certification | other",
      "any_of": ["alternative", "phrases"]
    }
  ]
}

Rules:

- `must_have` = stated as required / minimum qualifications.
- `nice_to_have` = preferred / bonus qualifications.
- `responsibility` = what the person will do (not a qualification).
- Atomic requirements: split compound qualifications into separate
  items — "SQL, APIs, data pipelines, and cloud services (GCP/AWS)"
  becomes four requirements ('SQL', 'APIs', 'data pipelines',
  'cloud services (GCP/AWS)'), each independently checkable against
  a resume. All split items inherit the same `kind` and `category`.
- Keep genuinely single requirements whole: alternative credential
  paths ("PhD or Master's + 5 years"), named methodologies, and
  degree+field pairs ("PhD in Computer Science") are one item each.
- `any_of`: when ONE requirement is satisfied by ANY of several
  interchangeable options — "experience with LangGraph, Langfuse,
  pgvector, or OpenSearch", "cloud services (GCP/AWS)", "Salesforce
  or HubSpot" — keep it as a single item and add `any_of` listing the
  alternative phrases verbatim. Omit `any_of` for ordinary
  requirements, and do NOT use it for alternative credential paths
  (those are different routes to the same qualification, not
  interchangeable skills).
- Keep `text` under 12 words. Merge duplicates. Max 30 requirements,
  must-haves first.
- Ignore boilerplate (EEO statements, benefits, application instructions).
