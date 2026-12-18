if (!Services.prefs.getBoolPref("nym.bookmarks.migrated", false)) {
  try {
    const bookmarks = lazy.PlacesUtils.bookmarks;
    const menu = await bookmarks.fetch(bookmarks.menuGuid);
    const item = await bookmarks.fetch({ parentGuid: menu.guid, index: 0 });
    if (item?.url?.href === "https://mullvad.net/" && item.title === "Mullvad VPN" &&
        item.lastModified.getTime() === item.dateAdded.getTime() &&
        Math.abs(item.dateAdded - menu.dateAdded) < 10000) {
      await bookmarks.update({ guid: item.guid, title: "Nym", url: "https://nym.com/" });
    }
    Services.prefs.setBoolPref("nym.bookmarks.migrated", true);
  } catch (error) {
    console.error(error);
  }
}
