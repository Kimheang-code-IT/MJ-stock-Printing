"""Small shared renderer for readable, escaped Telegram HTML trees."""
from dataclasses import dataclass, field
from html import escape


@dataclass(frozen=True)
class Branch:
    text: str
    children: list['Branch'] = field(default_factory=list)


def leaf(label: str, value) -> Branch:
    return Branch(f'{label}: {value if value is not None else "-"}')


def tree_message(title: str, branches: list[Branch]) -> str:
    lines: list[str] = []

    def walk(nodes: list[Branch], prefix: str = '') -> None:
        for index, node in enumerate(nodes):
            last = index == len(nodes) - 1
            # Keep user-entered newlines from impersonating sibling branches.
            text = ' '.join(str(node.text).split())
            if len(text) > 180:
                text = text[:177] + '…'
            lines.append(prefix + ('└── ' if last else '├── ') + text)
            walk(node.children, prefix + ('    ' if last else '│   '))

    walk(branches)
    return f'<b>{escape(title)}</b>\n{escape(chr(10).join(lines), quote=False)}'
