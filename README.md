# Poly Haven Assets Add-on

A Blender add-on to integrate our assets natively in the asset browser.

![Screenshot](/screenshot.jpg)

## Features

1. Downloads all assets from [Poly Haven](https://polyhaven.com/), and list them under their respective categories in the Asset Browser.
2. Lets you swap the resolution of an asset to higher/lower resolutions any time after import (most are at least 8K). On a model, this changes all of its materials together, also after you've made it real with Edit Asset.
3. Set the texture mapping scale to the correct real-world size according to the surfaces you've applied it to.
4. One-click setup of texture displacement with adaptive subdivision.
5. Simple HDRI controls: rotation, mirror, strength, gamma, color temperature, tint and saturation.
6. Simple texture controls: projection, tiling or size, rotation, surface detail (normal map, displacement or both), displacement and normal strength, brightness, saturation, tint and roughness. Models get brightness, saturation, tint and roughness for all of their materials. Each group of controls has its own reset button.
7. Box mapping for textures: choose between UV, Box and World Box projection, without needing UVs.
8. The asset's Poly Haven panel is also available in the left sidebar of the asset browser and in the Item tab of the 3D view sidebar.
9. Bulk Download: download many assets at once, in the background, at the resolutions you choose.
10. Bulk Delete Files: free up disk space by deleting the resolutions you no longer need.

## Installation

This add-on is meant to be purchased on [Superhive](https://superhivemarket.com/products/poly-haven-asset-browser?ref=3841) or through [Patreon](https://www.patreon.com/posts/70974704) to support our work making new assets.

> ## **Help make this add-on free for everyone!**
>
>  While all [our assets](https://polyhaven.com/all) are 100% free to download, it costs us a lot to create them. By selling this add-on, we've been able to grow Poly Haven, creating over 1000 new assets and improving the quality of our work.
>
> **However, we don't want to sell this add-on forever, we want to focus on free content and open access.**
>
> [Support us on Patreon](https://www.patreon.com/join/polyhaven/checkout?rid=6545111) with just $5 per month to get this add-on and help unlock it for the entire community. Once we reach 5000 patrons, it will be released for free to everyone. Until then, it's available only through Patreon, or by purchasing it on Superhive.
>
> [Read more about liberating this add-on](https://blog.polyhaven.com/liberating-our-blender-add-on/).
>
> [![roadmapImg](https://polyhaven.com/api/roadmapImg?m=light)](https://polyhaven.com/vaults)

1. Download the ZIP file...
    * From your [Superhive account page](https://superhivemarket.com/account/orders) if you purchased it there ($69).
    * From [this post on Patreon](https://www.patreon.com/posts/blender-asset-70974704) if you support us there ($5/m).
2. Install the zip file from Blender's User Preferences (do not unzip it first).
3. Enable the add-on.

For more detailed instructions, please check our [video guide and documentation](https://docs.polyhaven.com/en/guides/blender-addon).

## Support

If you need help, please check out the [user guide and documentation](https://docs.polyhaven.com/en/guides/blender-addon) first, then contact us using the link at the bottom of that page.

## Usage

> [A more detailed user guide and video demo is available here](https://docs.polyhaven.com/en/guides/blender-addon).

1. After enabling the add-on, [add a new Asset Library](https://file.coffee/u/sPrJY2-9578l2WjmmOA3n.png) in your preferences called `Poly Haven`. This is where assets will be downloaded to.
2. Open the asset browser editor and select the Poly Haven library at the top left.
3. Click the ***Fetch Assets*** button in the header of the asset browser.
4. After the initial download (which currently is around 3.3GB), simply drag and drop the assets into your scene.
5. We release new assets almost daily, so you can click that *Fetch Assets* button any time to download new assets.

### Bulk Download:

1. Open the *Fetch* dropdown in the header of the asset browser and click *Bulk Download...*. The first time, it takes a moment to look up the file sizes.
2. Choose the resolutions you want (2K, 4K, 8K, 16K or Highest), then filter the list by type, catalog or search, and tick the assets you want. The total size to download is shown under the list.
3. Click *Download*. The download runs in the background, with progress in the status bar, and you can cancel it at any time.
4. If a download is cancelled or interrupted, open *Bulk Download...* again to resume it. The dialog remembers your last job, so you can come back to it every now and then to top up your library with new assets. *Start Over* resets it.

### Bulk Delete Files:

1. Open the add-on's Preferences and expand *Bulk Delete Files*.
2. Click *Scan Library*, choose the resolutions to delete, and tick the assets they should be deleted from. 1K files are always kept.
3. Click *Delete Selected Files...* and confirm. You can download the files again later.

### Updating:

To check for a new version of the add-on, simply visit the add-on's Preferences in Blender and click the *Check now for update* button.

Alternatively, you can download the latest version and install it again from your [Superhive account page](https://superhivemarket.com/account/orders) or [this post on Patreon](https://www.patreon.com/posts/blender-asset-70974704).

## Credits

Box mapping idea by @savva-zakharov (#160)
