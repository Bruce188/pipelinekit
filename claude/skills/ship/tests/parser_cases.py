"""Inspect just the Markdown side in the parser unit tests."""

import ship_links as links


def parsed(body):
    rows = list(links.visible_lines(body))
    text = "\n".join(shown if not reason else "" for _, _, _, reason, shown in rows)
    return links._read(text, "o/r", list(links.coverage_lines(rows)))


def coverage_lines(body):
    return links.coverage_lines(links.visible_lines(body))


def partial_problem(body):
    return (
        links.visibility_problem(links.visible_lines(body))
        or parsed(body).partial_problem()
    )


def partial_issues(body):
    return parsed(body).parts


def named(body):
    return parsed(body).how


def closed_by(body):
    return parsed(body).closed_by()


def wanted(head, body):
    return parsed(body).wanted(head)


def covered_names(body, found, errors=None):
    return parsed(body).covered_names(found, errors)
