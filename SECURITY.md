# Security

Please do not write about a security problem in an issue. Everybody can read issues.

Report it in private instead: open the [Security page](https://github.com/puneet-chandna/Lattora/security) of the repository and
choose **Report a vulnerability**. Only the maintainers see the report. If you do not find that button, open an issue that only
asks for a private contact, without any detail of the problem.

Helpful in a report:

- the version (`lattora --version`) and your system
- what somebody could do with the problem
- the steps or a file that show it

Please try the newest [release](https://github.com/puneet-chandna/Lattora/releases/latest) first, because fixes go into new
releases and not into old ones.

Examples of security problems: an installation or update that accepts a changed download, a configuration, CSV or trace file that
writes outside the folder of the run, or a command that runs something you did not ask for. A wrong number in a result is a normal
bug: [report it here](https://github.com/puneet-chandna/Lattora/issues/new/choose).
