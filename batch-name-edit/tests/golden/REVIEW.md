# Golden corpus: review once

Every row: original name -> new name. Check each table; `(same)` means unchanged.
Folder rows are marked `[folder]`. Context: now = 2023-11-14 22:13:20 UTC, all files modified then.

## lowercase everything

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `img_0001.jpg` |  |
| `IMG_0002.jpeg` | `img_0002.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | (same) |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | (same) |  |
| `README` | `readme` |  |
| `Mr. Smith notes` | `mr. smith notes` |  |
| `café.txt` | (same) |  |
| `cafe\u0301.txt` | (same) |  |
| `emoji_😀👍🏽.png` | (same) |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | (same) |  |
| `the lord of the rings - part ii.mkv` | (same) |  |
| `  spaced   out  .txt` | (same) |  |
| `x.verylongextension_over20` | (same) |  |
| `Folder.d` [folder] | `folder.d` |  |

## smart title, roman numerals

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `Img_0001.JPG` |  |
| `IMG_0002.jpeg` | `Img_0002.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `Holiday Photo 2024-03-07.jpg` |  |
| `a.tar.gz` | `A.tar.gz` |  |
| `.bashrc` | `.Bashrc` |  |
| `README` | `Readme` |  |
| `Mr. Smith notes` | `Mr. Smith Notes` |  |
| `café.txt` | `Café.txt` |  |
| `cafe\u0301.txt` | `Cafe\u0301.txt` |  |
| `emoji_😀👍🏽.png` | `Emoji_😀👍🏽.png` |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | (same) |  |
| `the lord of the rings - part ii.mkv` | `The Lord of the Rings - Part II.mkv` |  |
| `  spaced   out  .txt` | `  Spaced   Out  .txt` |  |
| `x.verylongextension_over20` | `X.Verylongextension_Over20` |  |
| `Folder.d` [folder] | `Folder.D` |  |

## regex swap words

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | (same) |  |
| `IMG_0002.jpeg` | (same) |  |
| `holiday photo 2024-03-07.jpg` | `Photo HOLIDAY 2024-03-07.jpg` |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | (same) |  |
| `README` | (same) |  |
| `Mr. Smith notes` | (same) |  |
| `café.txt` | (same) |  |
| `cafe\u0301.txt` | (same) |  |
| `emoji_😀👍🏽.png` | (same) |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | (same) |  |
| `the lord of the rings - part ii.mkv` | `Lord THE of the rings - part ii.mkv` |  |
| `  spaced   out  .txt` | (same) |  |
| `x.verylongextension_over20` | (same) |  |
| `Folder.d` [folder] | (same) |  |

## replace spaces with underscores

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | (same) |  |
| `IMG_0002.jpeg` | (same) |  |
| `holiday photo 2024-03-07.jpg` | `holiday_photo_2024-03-07.jpg` |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | (same) |  |
| `README` | (same) |  |
| `Mr. Smith notes` | `Mr._Smith_notes` |  |
| `café.txt` | (same) |  |
| `cafe\u0301.txt` | (same) |  |
| `emoji_😀👍🏽.png` | (same) |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | (same) |  |
| `the lord of the rings - part ii.mkv` | `the_lord_of_the_rings_-_part_ii.mkv` |  |
| `  spaced   out  .txt` | `__spaced___out__.txt` |  |
| `x.verylongextension_over20` | (same) |  |
| `Folder.d` [folder] | (same) |  |

## remove accents + collapse + trim

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | (same) |  |
| `IMG_0002.jpeg` | (same) |  |
| `holiday photo 2024-03-07.jpg` | (same) |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | (same) |  |
| `README` | (same) |  |
| `Mr. Smith notes` | (same) |  |
| `café.txt` | `cafe.txt` |  |
| `cafe\u0301.txt` | `cafe.txt` |  |
| `emoji_😀👍🏽.png` | (same) |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | (same) |  |
| `the lord of the rings - part ii.mkv` | (same) |  |
| `  spaced   out  .txt` | `spaced out.txt` |  |
| `x.verylongextension_over20` | (same) |  |
| `Folder.d` [folder] | (same) |  |

## prefix numbering padded

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `001 - IMG_0001.JPG` |  |
| `IMG_0002.jpeg` | `002 - IMG_0002.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `003 - holiday photo 2024-03-07.jpg` |  |
| `a.tar.gz` | `004 - a.tar.gz` |  |
| `.bashrc` | `005 - .bashrc` |  |
| `README` | `006 - README` |  |
| `Mr. Smith notes` | `007 - Mr. Smith notes` |  |
| `café.txt` | `008 - café.txt` |  |
| `cafe\u0301.txt` | `009 - cafe\u0301.txt` |  |
| `emoji_😀👍🏽.png` | `010 - emoji_😀👍🏽.png` |  |
| `日本語.txt` | `011 - 日本語.txt` |  |
| `عربي.txt` | `012 - عربي.txt` |  |
| `the lord of the rings - part ii.mkv` | `013 - the lord of the rings - part ii.mkv` |  |
| `  spaced   out  .txt` | `014 -   spaced   out  .txt` |  |
| `x.verylongextension_over20` | `015 - x.verylongextension_over20` |  |
| `Folder.d` [folder] | `016 - Folder.d` |  |

## modified date prefix (UTC)

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `2023-11-14_IMG_0001.JPG` |  |
| `IMG_0002.jpeg` | `2023-11-14_IMG_0002.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `2023-11-14_holiday photo 2024-03-07.jpg` |  |
| `a.tar.gz` | `2023-11-14_a.tar.gz` |  |
| `.bashrc` | `2023-11-14_.bashrc` |  |
| `README` | `2023-11-14_README` |  |
| `Mr. Smith notes` | `2023-11-14_Mr. Smith notes` |  |
| `café.txt` | `2023-11-14_café.txt` |  |
| `cafe\u0301.txt` | `2023-11-14_cafe\u0301.txt` |  |
| `emoji_😀👍🏽.png` | `2023-11-14_emoji_😀👍🏽.png` |  |
| `日本語.txt` | `2023-11-14_日本語.txt` |  |
| `عربي.txt` | `2023-11-14_عربي.txt` |  |
| `the lord of the rings - part ii.mkv` | `2023-11-14_the lord of the rings - part ii.mkv` |  |
| `  spaced   out  .txt` | `2023-11-14_  spaced   out  .txt` |  |
| `x.verylongextension_over20` | `2023-11-14_x.verylongextension_over20` |  |
| `Folder.d` [folder] | `2023-11-14_Folder.d` |  |

## folder suffix + extension upper

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `IMG_0001_Pictures.JPG` |  |
| `IMG_0002.jpeg` | `IMG_0002_Pictures.JPEG` |  |
| `holiday photo 2024-03-07.jpg` | `holiday photo 2024-03-07_Pictures.JPG` |  |
| `a.tar.gz` | `a_Pictures.TAR.GZ` |  |
| `.bashrc` | `.bashrc_Pictures` |  |
| `README` | `README_Pictures` |  |
| `Mr. Smith notes` | `Mr. Smith notes_Pictures` |  |
| `café.txt` | `café_Pictures.TXT` |  |
| `cafe\u0301.txt` | `cafe\u0301_Pictures.TXT` |  |
| `emoji_😀👍🏽.png` | `emoji_😀👍🏽_Pictures.PNG` |  |
| `日本語.txt` | `日本語_Pictures.TXT` |  |
| `عربي.txt` | `عربي_Pictures.TXT` |  |
| `the lord of the rings - part ii.mkv` | `the lord of the rings - part ii_Pictures.MKV` |  |
| `  spaced   out  .txt` | `  spaced   out  _Pictures.TXT` |  |
| `x.verylongextension_over20` | `x.verylongextension_over20_Pictures` |  |
| `Folder.d` [folder] | `Folder.d_Pictures` |  |

## first 3 removed, moved to end

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `_0001~IMG.JPG` |  |
| `IMG_0002.jpeg` | `_0002~IMG.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `iday photo 2024-03-07~hol.jpg` |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | `shrc~.ba` |  |
| `README` | `DME~REA` |  |
| `Mr. Smith notes` | ` Smith notes~Mr.` |  |
| `café.txt` | `é~caf.txt` |  |
| `cafe\u0301.txt` | `e\u0301~caf.txt` |  |
| `emoji_😀👍🏽.png` | `ji_😀👍🏽~emo.png` |  |
| `日本語.txt` | (same) |  |
| `عربي.txt` | `ي~عرب.txt` |  |
| `the lord of the rings - part ii.mkv` | ` lord of the rings - part ii~the.mkv` |  |
| `  spaced   out  .txt` | `paced   out  ~  s.txt` |  |
| `x.verylongextension_over20` | `erylongextension_over20~x.v` |  |
| `Folder.d` [folder] | `der.d~Fol` |  |

## fixed name + dup suffix

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `pic.JPG` |  |
| `IMG_0002.jpeg` | `pic.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `pic.jpg` |  |
| `a.tar.gz` | `pic.tar.gz` |  |
| `.bashrc` | `pic` |  |
| `README` | `pic_1` | ADJUSTED |
| `Mr. Smith notes` | `pic_2` | ADJUSTED |
| `café.txt` | `pic.txt` |  |
| `cafe\u0301.txt` | `pic_1.txt` | ADJUSTED |
| `emoji_😀👍🏽.png` | `pic.png` |  |
| `日本語.txt` | `pic_2.txt` | ADJUSTED |
| `عربي.txt` | `pic_3.txt` | ADJUSTED |
| `the lord of the rings - part ii.mkv` | `pic.mkv` |  |
| `  spaced   out  .txt` | `pic_4.txt` | ADJUSTED |
| `x.verylongextension_over20` | `pic_3` | ADJUSTED |
| `Folder.d` [folder] | `pic_4` | ADJUSTED |

## reverse + NFC

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | `1000_GMI.JPG` |  |
| `IMG_0002.jpeg` | `2000_GMI.jpeg` |  |
| `holiday photo 2024-03-07.jpg` | `70-30-4202 otohp yadiloh.jpg` |  |
| `a.tar.gz` | (same) |  |
| `.bashrc` | `crhsab.` |  |
| `README` | `EMDAER` |  |
| `Mr. Smith notes` | `seton htimS .rM` |  |
| `café.txt` | `éfac.txt` |  |
| `cafe\u0301.txt` | `éfac.txt` |  |
| `emoji_😀👍🏽.png` | `👍🏽😀_ijome.png` |  |
| `日本語.txt` | `語本日.txt` |  |
| `عربي.txt` | `يبرع.txt` |  |
| `the lord of the rings - part ii.mkv` | `ii trap - sgnir eht fo drol eht.mkv` |  |
| `  spaced   out  .txt` | `  tuo   decaps  .txt` |  |
| `x.verylongextension_over20` | `02revo_noisnetxegnolyrev.x` |  |
| `Folder.d` [folder] | `d.redloF` |  |

## reformat ISO date

| original | new | notes |
|---|---|---|
| `IMG_0001.JPG` | (same) | NO_DATE_FOUND |
| `IMG_0002.jpeg` | (same) | NO_DATE_FOUND |
| `holiday photo 2024-03-07.jpg` | `holiday photo 07.03.2024.jpg` |  |
| `a.tar.gz` | (same) | NO_DATE_FOUND |
| `.bashrc` | (same) | NO_DATE_FOUND |
| `README` | (same) | NO_DATE_FOUND |
| `Mr. Smith notes` | (same) | NO_DATE_FOUND |
| `café.txt` | (same) | NO_DATE_FOUND |
| `cafe\u0301.txt` | (same) | NO_DATE_FOUND |
| `emoji_😀👍🏽.png` | (same) | NO_DATE_FOUND |
| `日本語.txt` | (same) | NO_DATE_FOUND |
| `عربي.txt` | (same) | NO_DATE_FOUND |
| `the lord of the rings - part ii.mkv` | (same) | NO_DATE_FOUND |
| `  spaced   out  .txt` | (same) | NO_DATE_FOUND |
| `x.verylongextension_over20` | (same) | NO_DATE_FOUND |
| `Folder.d` [folder] | (same) | NO_DATE_FOUND |
