# Licensing, and what the lists permit

*POM OS is released under AGPL-3.0-or-later, and the text is in the
repository's `LICENSE` file. This page records the intent, the agreement
contributors make, the licence of every list the filter imports, and the
files still to add. It is not legal advice.*

## Intent

POM OS is intended for anyone setting up a computer for themselves or for others.
Families, neighbours, schools and community groups should be able to help each other
install and configure it. The project began with Jewish families looking for a Linux
desktop that could support both everyday work and their own standards for filtering.

## The licence

The code is distributed under AGPL-3.0-or-later. The repository includes
the licence text and records third-party notices separately.

Contributions come in under the [contributor licence agreement](https://github.com/aareman/KosherOS/blob/master/CLA.md).
The contributor keeps the copyright in their work and grants the project a
licence to it, and that licence includes the right to publish the work
under other terms. Without it, every contribution would be fixed under
AGPL for good, and changing the project's licence later would need the
consent of each person who had ever contributed, or a rewrite of their
code. The agreement gives that right to the project's maintainer and to
nobody else; everyone else receives the code under AGPL. A version already
published under AGPL stays available under AGPL whatever happens later.
Agreeing takes one line in the description of a contributor's first pull
request.

Use a distinct name and artwork for independent distributions so families can
identify which project supplied an image and its updates.

## The imported lists

Licences were read from each source's own published terms, not from an
aggregator's summary. [Third-party notices](third-party.md) is the full
list with attribution for each.

### The category database: CC BY-SA 4.0

The category database is built from the University of Toulouse blacklists,
published under CC BY-SA 4.0: attribution and share-alike required,
commercial use permitted. What that means here:

- **Attribution** belongs in the product, not only in the source tree. The
  admin app shows the database's sources.
- **Share-alike.** The database is an adaptation, so it ships under CC
  BY-SA 4.0 and anyone may redistribute it, which is in keeping with the
  goal.
- **It does not reach the code.** The licence covers the data; a daemon
  reading a database is not an adaptation of it.
- **It does reach the curated supplement.** The project's own additions in
  `scripts/curated-sites.json` are merged into the same table and travel
  under the same terms. They are a gift to the commons rather than an
  asset.

The Toulouse page also carries, inside an HTML comment, an older metadata
block naming a non-commercial licence. The live licence link supersedes it.
A short email to the maintainer confirming BY-SA would close the question
permanently and is worth sending.

### The ad and tracker lists: fetched one by one

The `ads` category merges fourteen ad and tracker lists, each fetched from
its own maintainer under MIT, CC BY, CC BY-SA, CC0 or an explicit grant on
the maintainer's page. Two well-known lists are left out on purpose: MVPS
hosts and someonewhocares, both non-commercial.

They are left out even though POM OS is free, because of licence
incompatibility inside the database. The Toulouse data is BY-SA 4.0,
share-alike requires the adaptation to be BY-SA 4.0, and BY-SA 4.0 permits
commercial use. A work cannot be licensed under terms permitting commercial
use while containing material that forbids it, so merging the two lists in
would produce a file that could not be licensed at all. Leaving them out
costs nearly a quarter of the advertising coverage, which is worth knowing
plainly. EasyList is CC BY-SA 3.0 and therefore compatible, though it is in
adblock-filter syntax and would need its own parser; recovering coverage
from it is worthwhile follow-up work.

## Bundled components

The image bundles separate programs that run in their own processes, which
is aggregation rather than derivation, so none of their licences reaches
the daemon's own. The obligations that travel with the binaries still
apply. mitmproxy is MIT. SearXNG is AGPLv3, cloned at build time and run
behind the POM OS search front end; any modification to SearXNG itself
must be published. PaperWM and ArcMenu are GPL-family GNOME extensions.

The base image is Fedora, so the ISO redistributes a great deal of GPL and
LGPL software; Fedora publishes its own sources, which is ordinarily what
satisfies the offer-of-source obligation. "Fedora" is a trademark of Red
Hat. POM OS is a Fedora Remix, and Fedora's trademark guidelines govern
the "powered by Fedora" attribution.

## Files still to add

- SPDX headers across the source tree
- the remaining gaps in the third-party audit, where a component is marked
  "see upstream" rather than with its exact licence
