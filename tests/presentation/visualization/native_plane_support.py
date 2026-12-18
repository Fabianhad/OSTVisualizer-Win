class FakeProjectData:
    def __init__(self, page, *, selected_page_uids=None):
        pages = page if isinstance(page, list) else [page]
        self.pages = {item.uid: item for item in pages}
        self.selected_page_uids = list(
            selected_page_uids if selected_page_uids is not None else self.pages.keys()
        )

    def get_page(self, page_uid):
        return self.pages.get(page_uid)

    def get_selected_page_uids(self):
        return list(self.selected_page_uids)

    def get_last_selected_page_uid(self):
        return self.selected_page_uids[0] if self.selected_page_uids else None

    def get_image_layer_uid(self):
        return "image"


class FakePageCache:
    def __init__(self, image):
        self.image = image
        self.calls = []
        self.page_size = (720.0, 360.0)

    def get_page(self, file_path, page_index=0, scale=1.0, rotation=0):
        self.calls.append((file_path, page_index, scale, rotation))
        return self.image

    def get_page_size(self, _file_path, _page_index=0):
        return self.page_size

    def file_signature(self, file_path):
        return ("signature", file_path)
