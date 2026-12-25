# Milestone 1 sign-off

This is the record of the milestone 1 sign-off: what was run, what was found, and how it was checked. Nothing was emailed. Every notification was written to a file.

## Summary

| | OSF sign-off | PsychArchives |
|---|---|---|
| Preprints | 50 | 50 |
| Notified (file only) | 6 | 5 |
| Nothing to send | 44 | 27 |
| Left out | 0 | 18 |
| Issues found | 8 | 9 |
| False positives | 0 | 0 |

On the OSF sample, **2.0% of the DOIs kept were wrong** (10 of 492). The agreed target is 2%. None of the wrong DOIs led to a notification.

## What was run

- **OSF sign-off.** 50 OSF preprints, drawn at random from the test database. They don't overlap with the 50 used earlier while tuning the match rule. Every step ran: fetch, read references, DOI lookup with Crossref and OpenAlex, FLoRA and retraction checks, the match check, and delivery to files.
- **PsychArchives.** The first 50 preprints from PsychArchives, through the same steps.
- **Review block rerun.** Book reviews were blocked after the OSF run. The match check and delivery were then rerun on the OSF sample with the block in place. The result was the same 8 issues in the same 6 papers.

The match rule as built is described in [SPEC.md](../../SPEC.md), section 8, implementation note.

## How it was checked

- **Every issue** was read by hand. Each check confirmed that the cited DOI is the cited work, that the FLoRA entry really replicates or reproduces it, and that the paper doesn't already cite the replication.
- **Every kept DOI** at a match distance of 0.15 or more, and every one kept because title, first author and year agree, was read by hand against the citation. The closer matches were scanned for review and notice records, and none was wrong.

## Issues found

All 17 issues are replications or reproductions from FLoRA of a study the paper cites, where the paper doesn't cite the replication. The full list is in [findings.csv](findings.csv).

| Sample | Paper | Cited study | Replication outcome |
|---|---|---|---|
| OSF | vjghp_v1 | Willer et al. (2013) | failed |
| OSF | 5werz_v1 | Abeler et al. (2011) | failed |
| OSF | me6vf_v1 | Blötner & Mokros (2023) | successful |
| OSF | h5wjv_v1 | Brough et al. (2016) | successful; reproduction not checked |
| OSF | rg3jk_v1 | Muir & Moray (1996) | failed |
| OSF | xzetk_v1 | Milgram (1963) | successful; mixed |
| PsychArchives | 17879 | Brady et al. (2017); Graham et al. (2009) | successful; failed |
| PsychArchives | 17891 | Graham et al. (2009) | failed |
| PsychArchives | 17814.2 | Asch (1956) ×2; Payne et al. (2005); Schwarz & Clore (1983) | successful; mixed; failed |
| PsychArchives | 17912 | Hu & Bentler (1999) | mixed |
| PsychArchives | 18046 | Lemay & Clark (2008) | failed |

## DOIs

On the OSF sample, 2,778 references were read:

| Where the DOI came from | References |
|---|---|
| Printed in the reference | 1,707 |
| Crossref search | 510 |
| OpenAlex search | 97 |
| Read from the PDF | 17 |
| No DOI | 447 |

Every DOI found by search or read from the PDF is checked against the citation before it is used:

| Match check outcome | DOIs |
|---|---|
| Kept | 492 |
| Removed: title, author or year differ | 93 |
| Removed: book review | 22 |
| Removed: journal notice (correction, retraction) | 0 |
| Removed: no Crossref record | 17 |

### Wrong DOIs among those kept

Before the review block, 26 of 508 kept DOIs were wrong (5.1%). Blocking book reviews removed 16 of them and no correct ones. That leaves 10 of 492 (2.0%):

- 8 reports from organisations, such as the WHO and the World Bank, or an encyclopedia entry, matched to an unrelated record.
- 2 reviews whose Crossref record has no author, so nothing marks them as reviews.

By source, 8 of 427 Crossref matches (1.9%) and 2 of 60 OpenAlex matches (3.3%) are wrong. Each wrong DOI, its cause and whether it is blocked now is in [wrong-dois.csv](wrong-dois.csv).

## The Crossref fix

During sign-off, Crossref search was found to drop correct results when Crossref's own relevance score was low, which happens with short titles. Results are now judged on title, author and year. On the same 50 OSF papers:

| | Old rule | New rule |
|---|---|---|
| DOIs found by Crossref | 151 | 510 |
| Issues found | 7 | 8 |
| False positives | 0 | 0 |

The extra issue is the failed replication of Muir & Moray (1996). On the earlier 50 papers used for tuning, the fix found 529 DOIs instead of 124, and caught a cited paper that had been retracted.

## PsychArchives

Of the 18 papers left out, 13 have no public file. 4 of those are restricted or embargoed, and 9 are marked open access but their file links return 404. The other 5 are 3 old versions and 2 files that could not be used. The 9 open-access papers with no reachable file are a question for ZPID.

## Open

- Whether to notify a paper that already cites the retraction notice for a study it relies on.
- The remaining 2% of wrong DOIs. Blocking records with no author would remove most of them, but would also drop a few correct matches.
