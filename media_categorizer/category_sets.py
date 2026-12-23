"""Independent category sets, including migration from the legacy profile picker."""
from copy import deepcopy
import uuid

from .settings import normalize_categories


def validate_tab_name(name, existing=()):
    name = str(name).strip()
    if not name:
        raise ValueError('Введите название вкладки.')
    if len(name) > 80:
        raise ValueError('Название вкладки должно быть не длиннее 80 символов.')
    if any(ord(c) < 32 for c in name):
        raise ValueError('Название вкладки не должно содержать переносы строк.')
    if name.casefold() in {str(value).casefold() for value in existing}:
        raise ValueError('Вкладка с таким названием уже существует.')
    return name


class CategorySets:
    def __init__(self, settings):
        self.tabs = []
        raw = settings.get('category_tabs')
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict) or not str(item.get('name', '')).strip():
                    continue
                name = self.unique_name(str(item['name']).strip()[:80])
                identifier = item.get('id')
                if not isinstance(identifier, str) or not identifier or self.find(identifier):
                    identifier = uuid.uuid4().hex
                self.tabs.append(dict(id=identifier, name=name,
                                      categories=normalize_categories(item.get('categories'))))
        self.active_id = settings.get('active_category_tab')
        if not self.tabs:
            current = normalize_categories(settings.get('categories'))
            profiles = settings.get('category_profiles')
            if isinstance(profiles, dict):
                for name, categories in profiles.items():
                    if isinstance(name, str) and name.strip() and isinstance(categories, list) and categories:
                        self.tabs.append(dict(id=uuid.uuid4().hex, name=self.unique_name(name.strip()[:80]),
                                              categories=normalize_categories(categories)))
            matching = next((tab for tab in self.tabs if tab['categories'] == current), None)
            if matching:
                self.active_id = matching['id']
            else:
                tab = dict(id=uuid.uuid4().hex, name=self.unique_name('Основные'), categories=current)
                self.tabs.insert(0, tab)
                self.active_id = tab['id']
        if not self.find(self.active_id):
            self.active_id = self.tabs[0]['id']

    def find(self, identifier):
        return next((tab for tab in self.tabs if tab['id'] == identifier), None)

    @property
    def active(self):
        return self.find(self.active_id)

    def unique_name(self, base):
        base = ''.join(c if ord(c) >= 32 else ' ' for c in str(base)).strip()[:80] or 'Набор'
        names = {tab['name'].casefold() for tab in self.tabs}
        name, number = base, 2
        while name.casefold() in names:
            suffix = f' ({number})'
            name = base[:80-len(suffix)] + suffix
            number += 1
        return name

    def names_except(self, identifier=None):
        return [tab['name'] for tab in self.tabs if tab['id'] != identifier]

    def select(self, identifier):
        if self.find(identifier) is None:
            raise ValueError('Вкладка не найдена.')
        self.active_id = identifier
        return deepcopy(self.active['categories'])

    def update_active(self, categories, name=None):
        if name is not None:
            self.active['name'] = validate_tab_name(name, self.names_except(self.active_id))
        self.active['categories'] = deepcopy(normalize_categories(categories))

    def create(self, name, categories):
        name = validate_tab_name(name, self.names_except())
        tab = dict(id=uuid.uuid4().hex, name=name, categories=deepcopy(normalize_categories(categories)))
        self.tabs.append(tab)
        self.active_id = tab['id']
        return tab

    def rename(self, identifier, name):
        tab = self.find(identifier)
        if tab is None:
            raise ValueError('Вкладка не найдена.')
        tab['name'] = validate_tab_name(name, self.names_except(identifier))

    def delete(self, identifier):
        tab = self.find(identifier)
        if tab is None:
            raise ValueError('Вкладка не найдена.')
        if len(self.tabs) == 1:
            raise ValueError('Нельзя удалить последнюю вкладку. Сначала создайте другую.')
        index = self.tabs.index(tab)
        self.tabs.remove(tab)
        if self.active_id == identifier:
            self.active_id = self.tabs[min(index, len(self.tabs)-1)]['id']
        return deepcopy(self.active['categories'])

    def store(self, settings):
        settings['category_tabs'] = deepcopy(self.tabs)
        settings['active_category_tab'] = self.active_id
        # Keep the old fields readable by previous releases and settings exports.
        settings['categories'] = deepcopy(self.active['categories'])
        settings['category_profiles'] = {tab['name']: deepcopy(tab['categories']) for tab in self.tabs}
