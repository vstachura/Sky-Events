# How to measure your horizon mask

Trees, houses and hills hide part of your sky. A **horizon mask** is a short list that says, for each compass direction, how high above the horizon your view is blocked. Sky Events uses it so it never tells you to look at something that is behind your neighbour's oak.

You need one mask for each place you set up a telescope. It takes about 20 minutes, in daylight, and you only do it once (maybe twice, see "Seasons" below).

**Two words used below**

- **Compass direction** (also called *azimuth*): 0° is true north, 90° east, 180° south, 270° west.
- **Height** (also called *altitude*): the angle above the horizon. 0° is the horizon itself, 90° is straight up.

**What you end up with:** 36 numbers, one for every 10° of compass direction (0°, 10°, 20° ... 350°). Each number is the height of the tallest obstruction in that direction. Open sky is 0 (or 2 to 5 if you want a little margin).

```
Direction   0   10   20   30  ...  350
Height     25   28   22   18  ...   30
```

Choose one of the two ways below. Option A is faster and gives a more complete result. Option B needs nothing but a phone app.

---

## Where to stand (both options)

Stand where the telescope sits when you observe, and hold the phone at the height of the eyepiece. If the telescope is low, crouch. A mask measured from the wrong spot, even a few metres off, can be wrong by several degrees.

---

## Option A: A ring of photos (iPhone)

An iPhone's built-in Panorama mode only covers about 240° and stretches the picture, so it is not accurate enough. Take a ring of ordinary photos instead.

### Set up the phone (once)

1. **Settings > Privacy & Security > Location Services > Camera:** set to *While Using the App*. The phone then records which way each photo points.
2. **Settings > Camera > Formats:** choose **Most Compatible**, so photos are saved as JPEG files that are easy to open on any computer.
3. **Settings > Compass:** turn on **Use True North**.

### Take the photos

1. Put the phone on a tripod or a steady rest at eyepiece height. Hold it in **landscape** (sideways) and use the normal **1x** camera.
2. **Keep it level.** Open the **Measure** app, go to the **Level** tab, and check the phone reads 0° when it points at the horizon. A camera tilted up or down moves every reading, so this step matters most.
3. Open the **Compass** app and note which direction the phone faces. Write down the heading of your first photo.
4. Take **16 photos** in a full circle, turning about 22° (roughly a quarter turn every four photos) each time and keeping the phone level. Go clockwise. Each photo overlaps the next, which is what you want.
5. If the Sun is visible in one photo, write down the exact time. It helps double-check the directions later.

### Best conditions

- **Overcast or evenly lit sky** is ideal, because the sky is a uniform bright and easy to tell from trees.
- Avoid shooting straight into a low Sun, which blinds the camera.

### What to do with the photos

Copy all 16 photos into one folder on your computer (AirDrop, a USB cable, or iCloud for Windows all work). A person or tool then finds the edge between sky and obstruction in each photo, converts it to compass directions and heights using the direction stored in each photo, and gives you the 36 numbers.

---

## Option B: Measure it with a phone app

### What you need

- A phone app that shows a **compass heading** and a **tilt angle** together. Theodolite (iPhone and Android, paid) does both on the camera view. A free compass app plus a free inclinometer app also work.
- A pen and the table above, or the notes app.

### Steps

1. **Set the compass to true north.** Phone compasses show magnetic north by default, which differs from true north by several degrees in most places. You can look up the difference for your location with NOAA's magnetic field calculator, or switch your app to true north. On iPhone, Settings > Compass > Use True North.
2. **Face 0° (north).** Look along that direction and find the **highest** obstruction, such as the top of a tree or the roofline.
3. **Tilt the phone up** until it lines up with that highest point, and read the angle. That is the number for 0°.
4. **Turn 10°** and repeat, all the way round (0°, 10°, 20° ... 350°).
5. Write each reading down. In every direction use the **highest** point you can see there, not the average. If a narrow tree sits between two of your steps, use the larger height.

---

## Check your work

- **Polaris check:** after dark, true north is where Polaris is. It sits at a height equal to your latitude. If your 0° direction does not point at Polaris, your compass is off.
- **Sun check:** a Sun or Moon in one of your photos can be compared with where it should be at that time.
- **Repeat a few directions** a second time. If the numbers differ by more than 3 to 4°, something is interfering, so step away from metal such as a car or a steel railing.

## Seasons

Leafy trees block more sky in summer than bare trees do in winter. Measure in the season you observe most. If you want to be safe all year, use the **higher** number for any direction that has a deciduous tree, or measure again in the other season.

## Common mistakes

- **Phone not level** (Option A): the single biggest cause of bad readings.
- **Measuring from the wrong spot:** stand where the telescope sits.
- **Using the average height** instead of the tallest point.
- **Magnetic north instead of true north:** every direction ends up off by the same amount.
- **Metal nearby:** cars, steel fences and rebar bend a phone compass.
